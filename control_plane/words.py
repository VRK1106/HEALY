"""Turns agent records into the plain sentences, steps and checklists the dashboard shows."""

import re

STEPS = ("Detected", "Diagnosed", "Fix chosen", "Safety check", "Approval", "Fixing", "Verifying", "Outcome")

# status -> (label, step index, tone)
STATUS = {
    "DETECTED": ("Detected", 0, "info"),
    "TRIAGED": ("Classified", 1, "info"),
    "INVESTIGATING": ("Finding the cause", 1, "info"),
    "PLANNING": ("Choosing a fix", 2, "info"),
    "BACKOFF": ("Pausing before the next fix", 2, "warning"),
    "RISK_CHECK": ("Checking safety", 3, "info"),
    "AWAITING_APPROVAL": ("Waiting for approval", 4, "warning"),
    "EXECUTING": ("Applying the fix", 5, "info"),
    "QUARANTINING": ("Isolating the service", 5, "serious"),
    "VERIFYING": ("Verifying the fix", 6, "info"),
    "RESOLVED": ("Resolved", 7, "good"),
    "CLOSED_NOISE": ("Closed as harmless", 7, "neutral"),
    "QUARANTINED": ("Service isolated", 7, "critical"),
    "ESCALATED": ("Needs a person", 7, "critical"),
    "ESCALATED_NO_RCA": ("Needs a person: cause unknown", 7, "critical"),
}
ENDED = ("RESOLVED", "CLOSED_NOISE", "QUARANTINED", "ESCALATED", "ESCALATED_NO_RCA")

SYMPTOMS = {
    "resource_exhaustion_cpu": "CPU overload",
    "memory_leak": "Memory leak",
    "db_connection_exhaustion": "Database connections used up",
    "crash_loop": "Crash loop",
    "bad_deploy": "Bad release",
    "bad_config": "Bad configuration",
    "cloud_canary_latency": "Slow cloud service",
}

ACTIONS = {
    "collect_diagnostics": "Collect diagnostics from {t}",
    "restart_container": "Restart {t}",
    "scale_out": "Add a replica of {t}",
    "raise_resource_limits": "Give {t} more memory and CPU",
    "rollback_deployment": "Roll {t} back to the previous release",
    "flip_feature_flag": "Switch a feature flag on {t}",
    "clear_cache": "Clear the cache on {t}",
    "kill_idle_connections": "End idle database sessions of {t}",
    "shed_load": "Limit incoming traffic at {t}",
    "render_restart": "Restart {t}",
    "render_rollback": "Roll {t} back to the previous deploy",
    "quarantine": "Isolate {t} from the network",
}

RESULTS = {
    "PASS": ("Fixed it", "good"),
    "FAIL": ("Did not fix it", "critical"),
    "WORSE": ("Made it worse, undone", "critical"),
    "DENIED": ("Denied by a person", "neutral"),
    "TIMED_OUT": ("No answer, skipped", "warning"),
}

EVENTS = {
    "ANOMALY_DETECTED": ("Unusual signal", "warning"),
    "CLASSIFIED": ("Problem classified", "info"),
    "RCA_PRODUCED": ("Cause identified", "info"),
    "PLAN_PROPOSED": ("Fix proposed", "info"),
    "RISK_ASSESSED": ("Safety check", "info"),
    "APPROVAL_REQUESTED": ("Approval requested", "warning"),
    "APPROVED": ("Approved", "good"),
    "DENIED": ("Denied", "neutral"),
    "TIMED_OUT": ("Approval timed out", "warning"),
    "ACTION_STARTED": ("Fix started", "info"),
    "ACTION_FINISHED": ("Fix applied", "info"),
    "VERIFY_PASS": ("Verification passed", "good"),
    "VERIFY_FAIL": ("Verification failed", "critical"),
    "VERIFY_WORSE": ("Verification: worse", "critical"),
    "UNDO": ("Change undone", "warning"),
    "RESOLVED": ("Incident resolved", "good"),
    "QUARANTINED": ("Service isolated", "critical"),
    "RELEASED": ("Service released", "good"),
    "ESCALATED": ("Handed to a person", "critical"),
    "CLOSED_NOISE": ("Closed as harmless", "neutral"),
    "SUGGESTED": ("Suggestion only", "neutral"),
    "CIRCUIT_OPEN": ("Automation paused", "critical"),
    "MODE_CHANGED": ("Run mode changed", "neutral"),
    "POSTMORTEM": ("Report written", "neutral"),
    "REOPENED": ("Incident reopened", "warning"),
    "COLD_START": ("Cloud cold start, ignored", "neutral"),
}

STATES = {"green": ("Healthy", "good"), "amber": ("Under strain", "warning"),
          "red": ("Failing", "critical"), "quarantined": ("Isolated", "critical")}

MODES = {"ReadOnly": ("Watch only", "Sentinel suggests fixes and changes nothing."),
         "Review": ("Ask me every time", "Every fix waits for your approval."),
         "Autonomous": ("Fix safe things", "Safe fixes run alone. Risky ones wait for you.")}

# metric -> (label, limit that counts as trouble)
METRICS = {"latency_p95_ms": ("Response time, p95", 300.0), "error_rate": ("Failed requests", 0.02),
           "cpu_pct": ("CPU, of its limit", 85.0), "mem_pct": ("Memory, of its limit", 85.0)}
CLOUD_LATENCY_LIMIT = 1500.0


def status(code: str) -> dict:
    label, step, tone = STATUS.get(code, (code.replace("_", " ").capitalize(), 0, "neutral"))
    return {"code": code, "label": label, "step": step, "tone": tone, "ended": code in ENDED}


def symptom(code: str | None) -> str:
    return SYMPTOMS.get(code or "", "Unusual behaviour")


def action(name: str, target: str) -> str:
    return ACTIONS.get(name, name.replace("_", " ").capitalize() + " on {t}").format(t=target)


def result(code: str) -> dict:
    label, tone = RESULTS.get(code, (code, "neutral"))
    return {"label": label, "tone": tone}


def event(code: str) -> dict:
    label, tone = EVENTS.get(code, (code.replace("_", " ").capitalize(), "neutral"))
    return {"label": label, "tone": tone}


def state(code: str) -> dict:
    label, tone = STATES.get(code, (code, "neutral"))
    return {"label": label, "tone": tone}


def metric(key: str, value: float, service: str = "") -> dict:
    label, limit = METRICS[key]
    if key == "latency_p95_ms" and service == "cloud-canary":
        limit = CLOUD_LATENCY_LIMIT
    return {"label": label, "limit": limit, "value": number(key, value), "limit_text": number(key, limit),
            "over": value > limit}


def number(key: str, value: float) -> str:
    if key == "error_rate":
        return f"{value * 100:.1f}%"
    if key == "latency_p95_ms":
        return f"{value / 1000:.1f} s" if value >= 10_000 else f"{value:.0f} ms"
    return f"{value:.0f}%"


def plain(text: str) -> str:
    """Log summaries carry internal codes: spell actions and problem types out."""
    text = re.sub(r"\b(" + "|".join(ACTIONS) + r") on ([\w-]+)", lambda m: action(m[1], m[2]).lower(), text)
    for code, name in SYMPTOMS.items():
        text = text.replace(code, name[0].lower() + name[1:])
    for code in ACTIONS:
        if "_" in code:
            text = text.replace(code, code.replace("_", " "))
    text = re.sub(r"^RISKY score (\d+) for ", r"Needs a person, risk \1: ", text)
    text = re.sub(r"^SAFE score (\d+) for ", r"Safe to run alone, risk \1: ", text)
    text = re.sub(r"^REJECT ", "Refused: ", text)
    return text[:1].upper() + text[1:]


def duration(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    seconds = max(0, round(seconds))
    if seconds < 120:
        return f"{seconds} s"
    minutes, rest = divmod(seconds, 60)
    return f"{minutes} min" if rest == 0 else f"{minutes} min {rest} s"


def ratio(text) -> int | None:
    """Turn a summary such as "7/9" into a percentage for a bar, or None when it is not a ratio."""
    left, _, right = str(text).partition("/")
    try:
        return round(int(left) / int(right) * 100) if int(right) else None
    except (TypeError, ValueError):
        return None


def elapsed(record: dict, key: str) -> float | None:
    timings = record.get("timings") or {}
    if key in timings and "detected" in timings:
        return timings[key] - timings["detected"]
    return None


def headline(record: dict) -> str:
    return f"{symptom(record.get('symptom'))} in {record.get('root') or ', '.join(record.get('services', []))}"


def _current(record: dict) -> str:
    history = record.get("plan_history") or []
    return action(history[-1]["action"], history[-1]["target"]) if history else "a fix"


def story(record: dict) -> str:
    code, root = record.get("status", ""), record.get("root") or "a service"
    attempts = record.get("attempts_log") or []
    failed = sum(a["result"] in ("FAIL", "WORSE") for a in attempts)
    fixes = f"{failed} fix{'es' if failed != 1 else ''}"
    if code == "AWAITING_APPROVAL":
        return f"Sentinel wants to: {_current(record).lower()}. It will not do this until a person approves."
    if code == "EXECUTING":
        return f"Sentinel is applying this fix now: {_current(record).lower()}."
    if code == "VERIFYING":
        return f"The fix is applied ({_current(record).lower()}). Sentinel is measuring whether requests recover."
    if code == "RESOLVED":
        done = next((a for a in reversed(attempts) if a["result"] == "PASS"), None)
        what = action(done["action"], done["target"]) if done else "The fix"
        took = elapsed(record, "resolved")
        return f"{what} worked. Verification passed {duration(took)} after detection." if took is not None \
            else f"{what} worked and passed verification."
    if code == "QUARANTINED":
        return f"{fixes} did not work, so Sentinel cut {root} off from the application network."
    if code in ("ESCALATED", "ESCALATED_NO_RCA"):
        why = "could not find a cause" if code == "ESCALATED_NO_RCA" else "stopped automatic repair"
        return f"Sentinel {why}" + (f" after {fixes} failed." if failed else ".")
    if code == "CLOSED_NOISE":
        return "Judged to be harmless variation. Nothing was changed."
    count = record.get("raw_alerts", 0)
    if failed:
        return f"{fixes} did not work. Sentinel is working out what to try next on {root}."
    return f"{count} unusual signals were grouped into this incident. The likely source is {root}."


def next_step(record: dict) -> str:
    code, root = record.get("status", ""), record.get("root") or "the service"
    if code == "AWAITING_APPROVAL":
        return "Approve or deny the proposed fix."
    if code == "QUARANTINED":
        return f"Find out what is wrong with {root}, fix it, then release it from the Overview page."
    if code in ("ESCALATED", "ESCALATED_NO_RCA"):
        return f"Investigate {root} yourself. The evidence below is the starting point."
    if code in ("RESOLVED", "CLOSED_NOISE"):
        return "Nothing to do."
    return "Nothing yet. Sentinel is working on it."


def steps(record: dict, approvals: list) -> list[dict]:
    """The loop as a row of steps: done, current, upcoming or skipped."""
    now = status(record.get("status", ""))
    asked = bool(approvals) or now["code"] == "AWAITING_APPROVAL"
    acted = bool(record.get("attempts_log"))
    out = []
    for index, name in enumerate(STEPS):
        if index < now["step"]:
            kind = "done"
            if name == "Approval" and not asked:
                kind = "skipped"
            if now["ended"] and name in ("Fix chosen", "Safety check", "Fixing", "Verifying") and not acted \
                    and not record.get("plan_history"):
                kind = "skipped"
        elif index == now["step"]:
            kind = "end" if now["ended"] else "current"
        else:
            kind = "upcoming"
        label = now["label"] if kind == "end" else name
        out.append({"label": label, "kind": kind, "tone": now["tone"]})
    return out


def checklist(report: dict | None) -> list[dict]:
    """The pass criteria of the verifier, spelled out with the measured numbers."""
    post, base = (report or {}).get("post") or {}, (report or {}).get("baseline") or {}
    if post.get("error_rate") is None or post.get("p95") is None:
        return []
    reasons = " ".join(report.get("reasons") or [])
    rows = [{"label": "Fewer than 1 in 100 requests fail", "ok": post["error_rate"] < 0.01,
             "detail": f"{post['error_rate'] * 100:.1f}% failed"}]
    p, effect = report.get("p_value"), report.get("effect_size")
    if base.get("p95") and p is not None:
        limit = report.get("p95_limit_ms") or 1.2 * base["p95"]
        rows.append({"label": "Slowest 5% are close to normal", "ok": post["p95"] < limit,
                     "detail": f"{post['p95']:.0f} ms now, {base['p95']:.0f} ms before the incident, "
                               f"limit {limit:.0f} ms"})
        rows.append({"label": "No lasting slowdown (statistical test)", "ok": not (p < 0.01 and effect > 1.2),
                     "detail": f"typical request is {effect:.2f}x normal, p = {p:.3g}"})
    else:
        rows.append({"label": "Response time is within the fixed limit", "ok": "SLO" not in reasons,
                     "detail": f"{post['p95']:.0f} ms (not enough earlier data to compare)"})
    rows.append({"label": "Alarmed CPU and memory are back under their limits", "ok": "over its floor" not in reasons,
                 "detail": "" if "over its floor" not in reasons else "a signal is still too high"})
    rows.append({"label": "The service reports healthy", "ok": "not healthy" not in reasons, "detail": ""})
    return rows


def banner(health: dict, incidents: list, waiting: list) -> dict:
    """The one sentence at the top of the overview."""
    services = (health.get("snapshot") or {}).get("services") or {}
    isolated = [n for n, s in services.items() if s.get("state") == "quarantined"]
    sick = [n for n, s in services.items() if s.get("state") in ("red", "amber")]
    active = [i for i in incidents if i.get("phase") == "active"]
    held = [i for i in incidents if i.get("phase") == "held"]
    if not health.get("online"):
        return {"tone": "critical", "title": "The agent is not reporting",
                "text": "Nothing is being watched or repaired right now. Anything below is the last known state."}
    if waiting:
        many = len(waiting) != 1
        return {"tone": "warning", "title": f"{len(waiting)} decision{'s' if many else ''} waiting for you",
                "text": "Sentinel has paused a risky fix until a person answers. No answer counts as no.",
                "href": "/approvals", "cta": "Review and decide"}
    if isolated:
        return {"tone": "critical", "title": f"{', '.join(isolated)} isolated",
                "text": "Automatic repair failed. Investigate, then release the service below."}
    if active:
        top = active[0]
        return {"tone": "info", "title": f"Sentinel is handling {headline(top).lower()}",
                "text": f"{status(top['status'])['label']}. You do not need to do anything.",
                "href": f"/incidents/{top['id']}", "cta": "Follow the incident"}
    if held:
        return {"tone": "serious", "title": "An incident still needs a person", "text": story(held[0]),
                "href": f"/incidents/{held[0]['id']}", "cta": "Open the incident"}
    if sick:
        return {"tone": "warning", "title": f"{', '.join(sick)} looks unhealthy",
                "text": "No incident is open yet. Sentinel opens one when the signal persists."}
    if not services:
        return {"tone": "neutral", "title": "Waiting for the first readings", "text": "The agent is starting."}
    return {"tone": "good", "title": "All services are healthy", "text": "Nothing needs you."}

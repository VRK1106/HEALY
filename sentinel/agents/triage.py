"""Symptom classification: rules decide when the evidence is unambiguous, a small model otherwise."""
import json

from . import prompt
from .schemas import Triage

DB_TEXT = ("too many clients", "too many connections", "remaining connection slots")
# Every other class has a tell-tale sign that the rules would have found. Without it a model may not choose it.
OPEN_TO_MODEL = ("bad_config", "resource_exhaustion_cpu")


def rules(facts: dict) -> tuple[str, bool, str]:
    """(symptom class, decisive, why). Decisive findings are not left to a 4B model."""
    signals = {a["signal"] for a in facts["alerts"]}
    services = {a["service"] for a in facts["alerts"]}
    logs = " ".join(t["sample"].lower() for t in facts.get("templates", []))
    logs += " ".join(a.get("detail", "").lower() for a in facts["alerts"])
    if services == {"cloud-canary"}:
        return "cloud_canary_latency", True, "only the cloud canary is affected"
    if facts.get("deploys") and signals & {"error_rate", "log_new_template", "log_error_share"}:
        return "bad_deploy", True, "errors began after a new image was deployed"
    if any(t in logs for t in DB_TEXT):
        return "db_connection_exhaustion", True, "logs say the database refuses new connections"
    if signals & {"mem_pct", "oom_forecast"}:
        return "memory_leak", True, "memory is high or heading to its limit"
    if signals & {"down", "restarts"}:
        return "crash_loop", True, "containers are dying or restarting"
    if "cpu_pct" in signals:
        return "resource_exhaustion_cpu", True, "CPU is at its limit"
    if "error_rate" in signals:
        return "bad_config", False, "slow or failing with no resource or release cause"
    return "resource_exhaustion_cpu", False, "latency only"


def run(router, facts: dict, pack: dict, incident: str) -> dict:
    symptom, decisive, why = rules(facts)
    result = {"symptom_class": symptom, "is_noise": False, "rationale": why, "source": "rules",
              "rules_class": symptom}
    reply, model = router.structured("triage", prompt("triage"), json.dumps(pack), Triage, incident)
    if reply:
        result.update(source=model, model_class=reply.symptom_class, rationale=reply.rationale[:400] or why)
        if not decisive and reply.symptom_class in OPEN_TO_MODEL:
            result["symptom_class"] = reply.symptom_class
        # a model may call something noise, but never a critical incident
        result["is_noise"] = bool(reply.is_noise and facts["severity"] != "critical" and not decisive)
    return result

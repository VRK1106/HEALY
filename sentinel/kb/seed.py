"""Hand-written SYNTHETIC incidents and runbooks, so retrieval and ordering work on the first run.
They stand in until Adaption Adaptive Data rows are loaded (see sentinel/eval/adaption_data.py)."""
import json
from pathlib import Path

from . import similar

INCIDENTS = (
    ("inventory", "resource_exhaustion_cpu", "latency p95 high cpu_pct at limit", "scale_out", True),
    ("orders", "resource_exhaustion_cpu", "latency p95 high cpu throttled under burst", "scale_out", True),
    ("orders", "memory_leak", "mem_pct climbing oom_forecast OOMKilled", "restart_container", True),
    ("inventory", "memory_leak", "memory growth restarts", "restart_container", True),
    ("orders", "db_connection_exhaustion", "too many clients already error_rate database", "restart_container", True),
    ("inventory", "bad_deploy", "error_rate new exception template after image change", "rollback_deployment", True),
    ("inventory", "crash_loop", "restarts down container exited", "restart_container", True),
    ("cloud-canary", "cloud_canary_latency", "canary probe latency high", "render_restart", True),
)
RUNBOOKS = {
    "resource_exhaustion_cpu": "Add a replica first, restart second, raise limits last. Confirm p95 returns to baseline.",
    "memory_leak": "Restart clears leaked memory. If it returns soon, raise the limit, then roll back the release.",
    "db_connection_exhaustion": "Restart the caller that holds connections. Killing idle backends needs approval.",
    "crash_loop": "Restart once. If it keeps dying, roll back the last release.",
    "bad_deploy": "Errors that start with a new image: roll back with approval, then confirm the error rate.",
    "bad_config": "If restart, scale and limits all fail, isolate the service and call a human.",
    "cloud_canary_latency": "Restart on Render. A slow first probe followed by fast ones is a cold start.",
}


def load_invented(store, router, folder: str) -> int:
    """Rows fetched from Adaption Adaptive Data (data/adaption/*.jsonl), if any."""
    added = 0
    for path in sorted(Path(folder).glob("*.jsonl")):
        kind = "runbook" if "runbook" in path.stem else "incident"
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines()):
            try:
                row = json.loads(line)
            except ValueError:
                continue
            text = f"{row.get('enhanced_prompt') or ''} {row.get('enhanced_completion') or ''}".strip()
            if text:
                similar.add(store, router, f"{path.stem}-{n}", kind, f"{path.stem} {n}", text[:2000],
                            "synthetic (Adaption Adaptive Data)")
                added += 1
    return added


def seed(store, router) -> None:
    if store.query("SELECT 1 FROM kb_docs LIMIT 1"):
        return
    for n, (service, symptom, signs, action, worked) in enumerate(INCIDENTS, 1):
        text = f"{service} {symptom} {signs}. Action {action} {'recovered' if worked else 'did not recover'}."
        similar.add(store, router, f"seed-{n}", "incident", f"{symptom} on {service}", text, "synthetic seed")
        store.record_outcome(symptom, action, worked)
    for symptom, text in RUNBOOKS.items():
        similar.add(store, router, f"runbook-{symptom}", "runbook", symptom, f"{symptom}: {text}", "synthetic seed")

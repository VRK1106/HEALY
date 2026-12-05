"""Shared value types."""
import time
from dataclasses import asdict, dataclass, field
from typing import Literal, get_args

Symptom = Literal["resource_exhaustion_cpu", "memory_leak", "db_connection_exhaustion", "crash_loop",
                  "bad_deploy", "bad_config", "cloud_canary_latency"]
SYMPTOMS: tuple[str, ...] = get_args(Symptom)

ActionName = Literal["collect_diagnostics", "restart_container", "scale_out", "raise_resource_limits",
                     "rollback_deployment", "flip_feature_flag", "clear_cache", "kill_idle_connections",
                     "shed_load", "render_restart", "render_rollback", "quarantine"]
ACTIONS: tuple[str, ...] = get_args(ActionName)


@dataclass
class Anomaly:
    service: str
    signal: str            # latency_p95_ms | error_rate | cpu_pct | mem_pct | oom_forecast | down | restarts | log_*
    value: float
    z: float
    onset: float
    evidence_id: str
    detail: str = ""       # metric name or log template
    ts: float = field(default_factory=time.time)

    def dict(self) -> dict:
        return asdict(self)


@dataclass
class Evidence:
    id: str
    kind: str              # metric | log | deploy | graph
    service: str
    text: str
    value: float | None = None
    ts: float = field(default_factory=time.time)

    def dict(self) -> dict:
        return asdict(self)

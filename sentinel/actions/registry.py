"""The only actions that exist. Anything else, including every delete, is rejected."""
from dataclasses import dataclass, field

from .docker_actions import (ClearCache, CollectDiagnostics, FlipFeatureFlag, KillIdleConnections,
                             RaiseResourceLimits, RestartContainer, RollbackDeployment, ScaleOut, ShedLoad)
from .quarantine import Quarantine
from .render_actions import RenderRestart, RenderRollback

CLASSES = (CollectDiagnostics, RestartContainer, ScaleOut, RaiseResourceLimits, RollbackDeployment,
           FlipFeatureFlag, ClearCache, KillIdleConnections, ShedLoad, RenderRestart, RenderRollback,
           Quarantine)

# symptom class -> ordered rungs of (action, target role). "root" is the suspected component.
LADDERS: dict[str, list[tuple[str, str]]] = {
    "resource_exhaustion_cpu": [("scale_out", "root"), ("restart_container", "root"),
                                ("raise_resource_limits", "root")],
    "memory_leak": [("restart_container", "root"), ("raise_resource_limits", "root"),
                    ("rollback_deployment", "root")],
    "db_connection_exhaustion": [("restart_container", "root"), ("kill_idle_connections", "root"),
                                 ("shed_load", "gateway")],
    "crash_loop": [("restart_container", "root"), ("rollback_deployment", "root")],
    "bad_deploy": [("rollback_deployment", "root"), ("flip_feature_flag", "root"),
                   ("restart_container", "root")],
    "bad_config": [("restart_container", "root"), ("scale_out", "root"), ("raise_resource_limits", "root")],
    "cloud_canary_latency": [("render_restart", "root"), ("render_rollback", "root")],
}


@dataclass
class Environment:
    host: object
    settings: object
    redis: object = None
    render: object = None
    render_wait_s: float = 45
    previous_tag: dict = field(default_factory=dict)


class Registry:
    def __init__(self, env: Environment):
        self.env = env
        self.actions = {cls.name: cls(env) for cls in CLASSES}

    def get(self, name: str):
        return self.actions.get(name)

    def ladder(self, symptom: str, root: str) -> list[dict]:
        """Rungs whose action can be applied to its target at all."""
        rungs = []
        for action, role in LADDERS.get(symptom, []):
            target = root if role == "root" else role
            spec = self.actions[action]
            if not spec.targets or target in spec.targets:
                rungs.append({"action": action, "target": target})
        return rungs


def rung_key(action: str, target: str) -> str:
    return f"{action}:{target}"

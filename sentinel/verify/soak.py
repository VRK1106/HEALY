"""Verification run: wait healthy, fire synthetic requests, soak, then judge."""
import time

from ..config import CLOUD_SERVICE
from ..detect.robust_z import FLOORS
from .mannwhitney import judge

HEALTH_CAP_S = 30
SYNTHETIC = 30
BASELINE_S = 300
PRE_ACTION_S = 60


class Verifier:
    def __init__(self, host, probes, settings, latest_value):
        """latest_value(service, signal, since) returns the newest watcher sample after `since`."""
        self.host, self.probes, self.settings, self.latest = host, probes, settings, latest_value

    def route(self, target: str) -> tuple[str, str]:
        if target == CLOUD_SERVICE:
            return CLOUD_SERVICE, self.settings.canary_url.rstrip("/") + "/"
        return "gateway", self.settings.gateway_url.rstrip("/") + "/api/order"

    def wait_healthy(self, target: str) -> bool:
        deadline = time.time() + HEALTH_CAP_S
        while time.time() < deadline:
            if target == CLOUD_SERVICE:
                return True
            replicas = [r for r in self.host.of(target) if not r.quarantined]
            if replicas and all(r.status == "running" and r.health in ("healthy", "") for r in replicas):
                return True
            time.sleep(1)
        return False

    def baseline(self, target: str, onset: float) -> list:
        return self.probes.window(self.route(target)[0], onset - BASELINE_S, onset - 1)

    def pre_action(self, target: str, now: float) -> list:
        return self.probes.window(self.route(target)[0], now - PRE_ACTION_S, now)

    def run(self, target: str, baseline: list, pre_action: list, fired: list) -> dict:
        healthy = self.wait_healthy(target)
        key, url = self.route(target)
        start = time.time()
        for _ in range(SYNTHETIC):
            self.probes.fire(key, url)
        remaining = self.settings.soak_s - (time.time() - start)
        if remaining > 0:
            time.sleep(remaining)
        end = time.time()
        post = self.probes.window(key, start, end)
        still = []
        for service, signal in fired:
            if signal not in ("cpu_pct", "mem_pct"):
                continue                              # latency and errors are judged from probes
            value = self.latest(service, signal, end - 3 * self.settings.sample_s)
            if value is not None and value > FLOORS[signal][0]:
                still.append(f"{service}.{signal}={value:.0f}")
        report = judge(baseline, pre_action, post, still, 1500.0 if target == CLOUD_SERVICE else 300.0)
        if not healthy:
            report["reasons"].append(f"'{target}' not healthy within {HEALTH_CAP_S} s")
            if report["result"] == "PASS":
                report["result"] = "FAIL"
        report["soak_seconds"] = round(end - start)
        return report

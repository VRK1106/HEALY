"""Docker access through the socket proxy, limited to containers carrying the demo project label."""
import os
import subprocess
from dataclasses import dataclass

import docker
from docker.errors import APIError, NotFound

CONTROL_LABEL = "sentinel.role"
TARGET_NAMES = {"canary": "cloud-canary"}


@dataclass
class Replica:
    id: str
    name: str
    service: str
    ip: str
    status: str
    health: str
    restarts: int
    image: str
    started_at: str
    control: bool
    quarantined: bool


class DockerHost:
    def __init__(self, project: str, app_network: str, quarantine_network: str, project_dir: str, client=None):
        self.client = client or docker.from_env(timeout=30)
        self.project, self.app_network = project, app_network
        self.quarantine_network, self.project_dir = quarantine_network, project_dir
        self._cpu: dict[str, tuple[float, float]] = {}

    def replicas(self) -> list[Replica]:
        found = []
        label = f"com.docker.compose.project={self.project}"
        for c in self.client.containers.list(all=True, filters={"label": label}, ignore_removed=True):
            labels, state = c.labels, c.attrs.get("State", {})
            nets = c.attrs.get("NetworkSettings", {}).get("Networks") or {}
            service = labels.get("com.docker.compose.service", "")
            found.append(Replica(
                id=c.id, name=c.name, service=TARGET_NAMES.get(service, service),
                ip=(nets.get(self.app_network) or {}).get("IPAddress", ""),
                status=state.get("Status", ""), health=(state.get("Health") or {}).get("Status", ""),
                restarts=c.attrs.get("RestartCount", 0), image=c.attrs.get("Config", {}).get("Image", ""),
                started_at=state.get("StartedAt", ""), control=bool(labels.get(CONTROL_LABEL)),
                quarantined=self.quarantine_network in nets and self.app_network not in nets))
        return found

    def of(self, service: str) -> list[Replica]:
        return [r for r in self.replicas() if r.service == service and not r.control]

    def inventory(self, replicas: list[Replica] | None = None) -> dict:
        out: dict[str, dict] = {}
        for r in replicas if replicas is not None else self.replicas():
            e = out.setdefault(r.service, {"replicas": 0, "healthy": 0, "control": False,
                                           "quarantined": False, "image": r.image})
            e["replicas"] += 1
            e["healthy"] += r.status == "running" and r.health in ("healthy", "")
            e["control"] = e["control"] or r.control
            e["quarantined"] = e["quarantined"] or r.quarantined
        return out

    def container(self, replica_id: str):
        c = self.client.containers.get(replica_id)
        # Complete mediation: re-check the labels at the moment of use.
        if c.labels.get("com.docker.compose.project") != self.project or c.labels.get(CONTROL_LABEL):
            raise PermissionError(f"container {c.name} is outside the authorised demo targets")
        return c

    def usage(self, replica: Replica) -> tuple[float, float] | None:
        """(cpu percent of limit, memory percent of limit). CPU needs two calls, first returns None."""
        try:
            c = self.client.containers.get(replica.id)
            s = c.stats(stream=False, one_shot=True)
        except (NotFound, APIError):
            return None
        cpu, mem = s.get("cpu_stats", {}), s.get("memory_stats", {})
        if "usage" not in mem or "system_cpu_usage" not in cpu:
            return None
        host = c.attrs.get("HostConfig", {})
        cores = cpu.get("online_cpus") or 1
        if (host.get("CpuQuota") or 0) > 0:
            cores_limit = host["CpuQuota"] / (host.get("CpuPeriod") or 100000)
        elif (host.get("NanoCpus") or 0) > 0:
            cores_limit = host["NanoCpus"] / 1e9
        else:
            cores_limit = cores
        total, system = cpu["cpu_usage"]["total_usage"], cpu["system_cpu_usage"]
        previous = self._cpu.get(replica.id)
        self._cpu[replica.id] = (total, system)
        if not previous or system <= previous[1]:
            return None
        used_cores = max(0.0, total - previous[0]) / (system - previous[1]) * cores
        working = mem["usage"] - mem.get("stats", {}).get("inactive_file", 0)
        return min(150.0, used_cores / cores_limit * 100), working / mem["limit"] * 100

    def logs(self, replica_id: str, since: float | None = None, tail="all") -> list[str]:
        try:
            raw = self.client.containers.get(replica_id).logs(
                timestamps=True, since=int(since) if since else None, tail=tail)
        except (NotFound, APIError):
            return []
        return raw.decode("utf-8", "replace").splitlines()

    def compose(self, *args: str, env: dict | None = None) -> str:
        """Fixed argv only, never a shell."""
        command = ["docker", "compose", "-p", self.project, "--project-directory", self.project_dir,
                   "-f", os.path.join(self.project_dir, "docker-compose.yml"), *args]
        done = subprocess.run(command, capture_output=True, text=True, timeout=120,
                              env={**os.environ, **(env or {})})
        if done.returncode:
            raise RuntimeError(f"compose failed: {done.stderr.strip()[-400:]}")
        return done.stdout + done.stderr

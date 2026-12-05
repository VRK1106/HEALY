"""Typed Docker actions. Each has plan() (dry run text), apply() and, where possible, undo()."""
import time

import psycopg

from .base import Action, ActionResult

MEM_CEILING = 1536 * 1024 * 1024
CPU_QUOTA_CEILING = 200_000
MAX_REPLICAS = 3
STABLE_TAG = "good"
FEATURE_FLAGS = ("feature:inventory:new_reserve",)


class CollectDiagnostics(Action):
    name, base = "collect_diagnostics", 0

    def plan(self, target, params):
        return f"Read the last 200 log lines, resource stats and process list of '{target}'. Changes nothing."

    def apply(self, target, params):
        found = {}
        for r in self.env.host.of(target):
            c = self.env.host.container(r.id)
            found[r.name] = {"logs": self.env.host.logs(r.id, tail=200)[-20:],
                             "processes": len((c.top() or {}).get("Processes") or []),
                             "status": r.status, "restarts": r.restarts}
        return ActionResult(bool(found), {}, found)


class RestartContainer(Action):
    name, base = "restart_container", 1

    def plan(self, target, params):
        names = ", ".join(r.name for r in self.env.host.of(target))
        return f"Restart {names} (10 s stop timeout). Rollback: none needed, restart is idempotent."

    def apply(self, target, params):
        replicas = self.env.host.of(target)
        before = {r.name: r.started_at for r in replicas}
        for r in replicas:
            self.env.host.container(r.id).restart(timeout=10)
        after = {r.name: r.started_at for r in self.env.host.of(target)}
        changed = all(after.get(n) != t for n, t in before.items())
        return ActionResult(bool(before) and changed, before, after)


class ScaleOut(Action):
    name, base, targets = "scale_out", 1, ("orders", "inventory")

    def check(self, params):
        n = params.get("replicas")
        return "" if n is None or (isinstance(n, int) and 2 <= n <= MAX_REPLICAS) \
            else f"replicas must be an integer from 2 to {MAX_REPLICAS}"

    def _goal(self, target, params):
        return params.get("replicas") or min(len(self.env.host.of(target)) + 1, MAX_REPLICAS)

    def plan(self, target, params):
        have = len(self.env.host.of(target))
        return (f"docker compose up -d --scale {target}={self._goal(target, params)} (now {have}). "
                f"Rollback: scale back to {have}.")

    def apply(self, target, params):
        have, goal = len(self.env.host.of(target)), self._goal(target, params)
        if goal <= have:
            return ActionResult(False, {"replicas": have}, {"replicas": have}, error=f"already at {have} replicas")
        self._scale(target, goal)
        return ActionResult(True, {"replicas": have}, {"replicas": goal}, undo={"replicas": have})

    def _scale(self, target, n):
        self.env.host.compose("up", "-d", "--no-deps", "--no-recreate", "--no-build",
                              "--scale", f"{target}={n}", target)

    def undo(self, target, token):
        self._scale(target, token["replicas"])


class RaiseResourceLimits(Action):
    name, base, targets = "raise_resource_limits", 1, ("gateway", "orders", "inventory")

    def _next(self, container):
        host = container.attrs["HostConfig"]
        mem, quota = host.get("Memory") or 0, host.get("CpuQuota") or 0
        return (mem, quota), (min(int(mem * 1.5), MEM_CEILING) if mem else 0,
                              min(int(quota * 1.5), CPU_QUOTA_CEILING) if quota > 0 else 0)

    def plan(self, target, params):
        lines = []
        for r in self.env.host.of(target):
            old, new = self._next(self.env.host.container(r.id))
            lines.append(f"{r.name}: memory {old[0] >> 20}->{new[0] >> 20} MiB, cpu quota {old[1]}->{new[1]}")
        return "Raise limits by 1.5x up to the ceiling. " + "; ".join(lines) + ". Rollback: restore old limits."

    def apply(self, target, params):
        before, after = {}, {}
        for r in self.env.host.of(target):
            c = self.env.host.container(r.id)
            old, new = self._next(c)
            if new == old:
                continue
            self._update(c, *new)
            before[r.id], after[r.id] = list(old), list(new)
        if not after:
            return ActionResult(False, before, after, error="limits are already at the ceiling")
        return ActionResult(True, before, after, undo=before)

    @staticmethod
    def _update(container, mem, quota):
        changes = {}
        if mem:
            changes.update(mem_limit=mem, memswap_limit=mem)
        if quota:
            changes.update(cpu_quota=quota, cpu_period=100_000)
        container.update(**changes)

    def undo(self, target, token):
        for replica_id, (mem, quota) in token.items():
            self._update(self.env.host.container(replica_id), mem, quota)


class RollbackDeployment(Action):
    name, base, targets = "rollback_deployment", 3, ("inventory",)

    def _tags(self, target):
        replicas = self.env.host.of(target)
        current = replicas[0].image.rsplit(":", 1)[-1] if replicas else ""
        previous = self.env.previous_tag.get(target) or STABLE_TAG
        return current, previous, len(replicas) or 1

    def plan(self, target, params):
        current, previous, n = self._tags(target)
        return (f"Redeploy '{target}' from image tag '{current}' back to '{previous}' ({n} replica(s)). "
                f"Rollback path: redeploy '{current}'.")

    def apply(self, target, params):
        current, previous, n = self._tags(target)
        if current == previous:
            return ActionResult(False, {"tag": current}, {"tag": current}, error="no earlier release to return to")
        self._deploy(target, previous, n)
        return ActionResult(True, {"tag": current}, {"tag": previous}, undo={"tag": current, "replicas": n})

    def _deploy(self, target, tag, n):
        self.env.host.compose("up", "-d", "--no-deps", "--no-build", "--scale", f"{target}={n}", target,
                              env={f"{target.upper()}_TAG": tag})

    def undo(self, target, token):
        self._deploy(target, token["tag"], token["replicas"])


class FlipFeatureFlag(Action):
    name, base, targets = "flip_feature_flag", 1, ("inventory",)

    def check(self, params):
        return "" if params.get("flag", FEATURE_FLAGS[0]) in FEATURE_FLAGS else "unknown feature flag"

    def plan(self, target, params):
        return f"Set {params.get('flag', FEATURE_FLAGS[0])}=off. Rollback: restore the old value."

    def apply(self, target, params):
        key = params.get("flag", FEATURE_FLAGS[0])
        old = self.env.redis.get(key)
        self.env.redis.set(key, "off")
        return ActionResult(True, {key: old}, {key: "off"}, undo={"key": key, "old": old})

    def undo(self, target, token):
        if token["old"] is None:
            self.env.redis.delete(token["key"])
        else:
            self.env.redis.set(token["key"], token["old"])


class ClearCache(Action):
    name, base, targets = "clear_cache", 2, ("redis",)

    def plan(self, target, params):
        return "Delete only the cache:* keys. Flags are untouched. The cache refills by itself."

    def apply(self, target, params):
        keys = list(self.env.redis.scan_iter("cache:*"))
        if keys:
            self.env.redis.delete(*keys)
        return ActionResult(True, {"keys": len(keys)}, {"keys": 0})


class KillIdleConnections(Action):
    name, base, reversible, targets = "kill_idle_connections", 3, False, ("orders", "inventory")
    SELECT = ("SELECT pid FROM pg_stat_activity WHERE usename = 'app' AND state LIKE 'idle%%' "
              "AND client_addr = ANY(%s::inet[])")

    def plan(self, target, params):
        return (f"Cancel, then terminate, idle PostgreSQL connections opened by '{target}'. "
                "Not reversible: clients must reconnect.")

    def apply(self, target, params):
        addresses = [r.ip for r in self.env.host.of(target) if r.ip]
        with psycopg.connect(self.env.settings.postgres_admin_url, autocommit=True, connect_timeout=5) as db:
            pids = [row[0] for row in db.execute(self.SELECT, (addresses,))]
            for pid in pids:
                db.execute("SELECT pg_cancel_backend(%s)", (pid,))
            time.sleep(1)
            left = [row[0] for row in db.execute(self.SELECT, (addresses,))]
            for pid in left:
                db.execute("SELECT pg_terminate_backend(%s)", (pid,))
        return ActionResult(bool(pids), {"idle": len(pids)}, {"terminated": len(left)},
                            error="" if pids else "no idle connections from this service")


class ShedLoad(Action):
    name, base, targets = "shed_load", 3, ("gateway",)

    def check(self, params):
        share = params.get("share", 0.3)
        return "" if isinstance(share, (int, float)) and 0 < share <= 0.5 else "share must be in (0, 0.5]"

    def plan(self, target, params):
        return (f"Reject {params.get('share', 0.3):.0%} of requests at the gateway. USERS ARE AFFECTED. "
                "Rollback: remove the limiter.")

    def apply(self, target, params):
        share = params.get("share", 0.3)
        self.env.redis.set("gateway:shed", share, ex=900)
        return ActionResult(True, {"shed": 0}, {"shed": share}, undo={})

    def undo(self, target, token):
        self.env.redis.delete("gateway:shed")

"""Sentinel core: watch, correlate, and drive one remediation graph per incident."""
import logging
import queue
import sqlite3
import threading
import time
from collections import deque
from contextlib import contextmanager

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from . import graph as graph_module
from .actions.registry import Environment, Registry
from .collect.logs_drain3 import LogWatcher
from .collect.probes import MetricsScraper, ProbeBuffer, classify_cloud
from .config import APP_SERVICES, CLOUD_SERVICE, METRIC_SERVICES
from .correlate import evidence as evidence_pack
from .correlate.fingerprint import Correlator, Incident, fingerprint
from .correlate.graph import Dependencies
from .correlate.rank_pagerank import rank
from .detect.predict_tte import ALERT_TTE_S, MemoryForecast
from .detect.robust_z import FLOORS, Detector, Series
from .kb import similar
from .kb.seed import seed
from .models import Anomaly, Evidence
from .safety import injection, risk_guard
from .safety.budget import Budget
from .safety.redact import Redactor
from .verify.soak import Verifier

log = logging.getLogger("sentinel")
MODES = ("ReadOnly", "Review", "Autonomous")
CLOUD_FLOOR_MS, CLOUD_MAD_MS = 1500.0, 50.0
HISTORY = 60
LOG_SIGNAL_Z = 5.0


class Engine:
    def __init__(self, settings, store, host, llm, notifier, redis_client=None, render=None, sleep=time.sleep):
        self.settings, self.store, self.host, self.llm, self.notifier = settings, store, host, llm, notifier
        self.sleep = sleep
        self.lock = threading.RLock()
        self.deps = Dependencies.from_compose(f"{settings.project_dir}/docker-compose.yml")
        self.detector, self.forecast = new_detector(), MemoryForecast()
        self.correlator = Correlator(self.deps)
        self.budget, self.redactor = Budget(), Redactor()
        self.logs = LogWatcher(settings.warmup_s)
        self.scraper, self.probes = MetricsScraper(), ProbeBuffer()
        self.env = Environment(host=host, settings=settings, redis=redis_client, render=render)
        self.registry = Registry(self.env)
        self.verifier = Verifier(host, self.probes, settings, self.latest)
        self.mode = settings.run_mode if settings.run_mode in MODES else "Review"
        self.records: dict[str, dict] = {}
        self.history: dict[str, dict[str, deque]] = {}
        self.recent_lines: dict[str, deque] = {}
        self.images: dict[str, str] = {}
        self.deploys: deque = deque(maxlen=20)
        self.restarts: dict[str, int] = {}
        self.down_streak: dict[str, int] = {}
        self.log_since: dict[str, float] = {}
        self.last_logged: dict[str, str] = {}
        self.tte: dict[str, float] = {}
        self.inventory: dict = {}
        self.counter = {"m": 0, "l": 0, "d": 0}
        self.jobs: queue.Queue = queue.Queue()
        self.busy = ""
        path = ":memory:" if settings.data_dir == ":memory:" else f"{settings.data_dir}/checkpoints.db"
        self.graph = graph_module.build(self, SqliteSaver(sqlite3.connect(path, check_same_thread=False)))

    # ---------------------------------------------------------------- records and audit
    def record(self, iid: str) -> dict:
        with self.lock:
            if iid not in self.records:
                self.records[iid] = self.store.incident(iid)
            return self.records[iid]

    @contextmanager
    def edit(self, iid: str):
        with self.lock:
            record = self.record(iid)
            yield record
            self.store.save_incident(record)

    def audit(self, iid: str, kind: str, actor: str = "sentinel", payload: dict | None = None):
        row = self.store.append(iid, kind, actor, self.redactor.deep(payload or {}))
        log.info("%s %s %s", iid, kind, (payload or {}).get("summary", ""))
        return row

    # ---------------------------------------------------------------- watching
    def evidence(self, kind: str, service: str, text: str, value=None) -> Evidence:
        prefix = {"metric": "m", "log": "l", "deploy": "d"}[kind]
        self.counter[prefix] += 1
        return Evidence(f"{prefix}_{int(time.time()) % 100000}{self.counter[prefix]}", kind, service, text, value)

    def latest(self, service: str, signal: str, since: float):
        points = self.history.get(service, {}).get(signal)
        return points[-1][1] if points and points[-1][0] >= since else None

    def observe(self, service: str, signal: str, value: float, now: float):
        """One metric sample: keep history, run the detector, raise an anomaly when it persists."""
        self.history.setdefault(service, {}).setdefault(signal, deque(maxlen=HISTORY)).append((now, value))
        if signal not in FLOORS:
            return None
        # while memory is forecast to run out, its climb must not become the new normal
        frozen = signal == "mem_pct" and service in self.tte
        flagged, z, onset = self.detector.push(service, signal, now, value, frozen)
        if not flagged:
            return None
        usual = self.detector.baseline_median(service, signal) or 0.0
        label, text = {
            "latency_p95_ms": ("ms", f"{service} p95 latency {value:.0f} ms, usual {usual:.0f} ms"),
            "error_rate": ("", f"{service} error rate {value * 100:.1f} percent, usual {usual * 100:.1f} percent"),
            "cpu_pct": ("%", f"{service} CPU at {value:.0f} percent of its limit, usual {usual:.0f} percent"),
            "mem_pct": ("%", f"{service} memory at {value:.0f} percent of its limit, usual {usual:.0f} percent"),
        }[signal]
        item = self.evidence("metric", service, text, round(value, 4))
        return (Anomaly(service, signal, round(value, 4), round(z, 1), onset, item.id, signal, now), item)

    def tick(self, now: float | None = None) -> None:
        now = now or time.time()
        replicas = self.host.replicas()
        self.inventory = self.host.inventory(replicas)
        if self.settings.canary_url or self.settings.render_canary_id:
            self.inventory.setdefault(CLOUD_SERVICE, {"replicas": 1, "healthy": 1, "control": False,
                                                      "quarantined": False, "image": "render"})
            self.inventory[CLOUD_SERVICE]["control"] = False
        found = []
        for service in APP_SERVICES:
            mine = [r for r in replicas if r.service == service and not r.control]
            live = [r for r in mine if not r.quarantined]
            if not live:
                continue
            self._track_deploy(service, mine, now)
            found += self._health(service, live, now)
            running = [r for r in live if r.status == "running"]
            usage = [u for u in (self.host.usage(r) for r in running) if u]
            if usage:
                cpu = sum(u[0] for u in usage) / len(usage)
                mem = max(u[1] for u in usage)
                found.append(self.observe(service, "cpu_pct", cpu, now))
                found.append(self._forecast(service, mem, now))
                found.append(self.observe(service, "mem_pct", mem, now))
            if service in METRIC_SERVICES:
                sample = self.scraper.sample(running)
                if sample:
                    found.append(self.observe(service, "latency_p95_ms", sample["p95_ms"], now))
                    found.append(self.observe(service, "error_rate", sample["error_rate"], now))
                    self.history[service].setdefault("rps", deque(maxlen=HISTORY)).append(
                        (now, sample["count"] / self.settings.sample_s))
                found += self._logs(service, running, now)
        self.ingest([f for f in found if f], now)
        self._timeouts()
        for incident in self.correlator.expire(now):
            if self.store.incident(incident.id):
                with self.edit(incident.id) as record:
                    record["phase"] = "closed"

    def _track_deploy(self, service, replicas, now):
        image = max(replicas, key=lambda r: r.started_at).image
        previous = self.images.get(service)
        self.images[service] = image
        if previous and previous != image:
            old, new = previous.rsplit(":", 1)[-1], image.rsplit(":", 1)[-1]
            self.env.previous_tag[service] = old
            self.deploys.append({"service": service, "from": old, "to": new, "ts": now})

    def _health(self, service, replicas, now):
        found = []
        broken = [r for r in replicas if r.status != "running" or r.health == "unhealthy"]
        self.down_streak[service] = self.down_streak.get(service, 0) + 1 if broken else 0
        if self.down_streak[service] >= 2:
            item = self.evidence("metric", service, f"{service} container {broken[0].status} {broken[0].health}")
            found.append((Anomaly(service, "down", len(broken), 20.0, now - self.settings.sample_s,
                                  item.id, "health", now), item))
        count = sum(r.restarts for r in replicas)
        if count > self.restarts.get(service, count):
            item = self.evidence("metric", service, f"{service} restarted by Docker, restart count {count}", count)
            found.append((Anomaly(service, "restarts", count, 20.0, now, item.id, "restarts", now), item))
        self.restarts[service] = count
        return found

    def _forecast(self, service, mem, now):
        left = self.forecast.push(service, now, mem)
        if left is None or left > ALERT_TTE_S:
            self.tte.pop(service, None)
            return None
        self.tte[service] = left
        item = self.evidence("metric", service, f"{service} memory at {mem:.0f} percent and rising, "
                                                f"limit in about {left:.0f} seconds", round(mem, 1))
        return (Anomaly(service, "oom_forecast", round(left), 10.0, now, item.id, "theil_sen", now), item)

    def _logs(self, service, replicas, now):
        lines = []
        for r in replicas:
            since = self.log_since.get(r.id, now - self.settings.sample_s)
            for line in self.host.logs(r.id, since=since):
                stamp = line.split(" ", 1)[0]
                if stamp > self.last_logged.get(r.id, ""):
                    self.last_logged[r.id] = stamp
                    lines.append(line)
            self.log_since[r.id] = now - 1
        kept = self.recent_lines.setdefault(service, deque(maxlen=300))
        kept.extend((now, line.split(" ", 1)[-1]) for line in lines if " heartbeat " not in line)
        found = []
        for signal in self.logs.feed(service, lines, now):
            item = self.evidence("log", service, self.redactor.text(signal["sample"]))
            found.append((Anomaly(service, signal["signal"], signal["value"], LOG_SIGNAL_Z, now, item.id,
                                  self.redactor.text(signal["detail"]), now), item))
        return found

    def ingest(self, found: list, now: float) -> None:
        """Correlate a whole sweep before opening anything, so one fault never starts two runs."""
        merges = []
        with self.lock:
            for anomaly, item in found:
                incident, event = self.correlator.add(anomaly, now)
                if incident is None:
                    continue
                incident.evidence[item.id] = item.dict()
                if incident.started:
                    merges.append((incident, anomaly, item, event == "new_alert"))
            fresh = [i for i in self.correlator.incidents.values() if i.phase == "active" and not i.started]
            for incident in fresh:
                incident.started = True
        for incident in fresh:
            self._open(incident, now)
        for merge in merges:
            self._merge(*merge)

    def _open(self, incident: Incident, now: float):
        pending = incident.evidence
        alerts = [a.dict() for a in incident.alerts.values()]
        root = (rank(list(incident.alerts.values()), self.deps) or [{"component": alerts[0]["service"]}])[0]
        with self.lock:
            record = self.store.incident(incident.id) or {"id": incident.id, "evidence": {}, "attempts_log": []}
            record.update(status="DETECTED", phase="active", opened=now, onset=incident.onset,
                          reopened=incident.reopened, severity=incident.severity, services=sorted(incident.services),
                          alerts=alerts, raw_alerts=incident.raw_alerts, root=root["component"],
                          timings={"detected": now}, priority=incident.priority(self.deps))
            record["evidence"].update({a["evidence_id"]: pending[a["evidence_id"]]
                                       for a in alerts if a["evidence_id"] in pending})
            record["baseline"] = [list(s) for s in self.verifier.baseline(root["component"], incident.onset)]
            self.records[incident.id] = record
            self.store.save_incident(record)
        for a in alerts:
            self.audit(incident.id, "ANOMALY_DETECTED",
                       payload={"summary": record["evidence"].get(a["evidence_id"], {}).get("text", a["signal"]),
                                "service": a["service"], "signal": a["signal"], "z": a["z"],
                                "evidence_id": a["evidence_id"]})
        self.jobs.put((now + self.settings.settle_s, incident.id, {"incident_id": incident.id}))

    def _merge(self, incident, anomaly, item, is_new):
        if not self.store.incident(incident.id):
            return
        with self.edit(incident.id) as record:
            key = fingerprint(anomaly)
            known = {fingerprint(Anomaly(**a)): i for i, a in enumerate(record["alerts"])}
            if key in known:
                record["alerts"][known[key]] = incident.alerts[key].dict()
            else:
                record["alerts"].append(anomaly.dict())
                record["evidence"][item.id] = item.dict()
            record.update(services=sorted(incident.services), severity=incident.severity,
                          raw_alerts=incident.raw_alerts, priority=incident.priority(self.deps))
        if is_new and key not in known:
            self.audit(incident.id, "ANOMALY_DETECTED", payload={
                "summary": item.text, "service": anomaly.service, "signal": anomaly.signal, "z": anomaly.z,
                "evidence_id": item.id})

    def probe_cloud(self) -> None:
        url = self.settings.canary_url.rstrip("/") + "/"
        took, error = self.probes.fire(CLOUD_SERVICE, url)
        if took >= CLOUD_FLOOR_MS:
            retries = [self.probes.fire(CLOUD_SERVICE, url)[0] for _ in range(2)]
            if classify_cloud(took, retries, CLOUD_FLOOR_MS) == "COLD_START":
                self.audit("-", "COLD_START", payload={
                    "summary": f"canary first probe {took:.0f} ms then fast: cold start, no action"})
                return
        now = time.time()
        found = [self.observe(CLOUD_SERVICE, "latency_p95_ms", took, now),
                 self.observe(CLOUD_SERVICE, "error_rate", float(error), now)]
        self.ingest([f for f in found if f], now)

    # ---------------------------------------------------------------- facts handed to the graph
    def facts(self, iid: str) -> dict:
        record = self.record(iid)
        involved = set(record["services"])
        deploys = [d for d in self.deploys if d["service"] in involved and d["ts"] >= record["onset"] - 120
                   and d["to"] != "good"]
        templates = [t for s in record["services"] for t in self.logs.top_templates(s, 3)]
        return {"alerts": record["alerts"], "severity": record["severity"], "evidence": record["evidence"],
                "templates": templates, "deploys": deploys}

    def build_pack(self, iid: str) -> dict:
        with self.edit(iid) as record:
            anomalies = [Anomaly(**a) for a in record["alerts"]]
            ranked = rank(anomalies, self.deps)
            facts = self.facts(iid)
            for d in facts["deploys"]:
                if not any(e["kind"] == "deploy" and e["service"] == d["service"] for e in record["evidence"].values()):
                    item = self.evidence("deploy", d["service"],
                                         f"{d['service']} was redeployed from tag {d['from']} to {d['to']}")
                    record["evidence"][item.id] = item.dict()
            top = ranked[0]["component"] if ranked else ""
            templates = (self.logs.top_templates(top, 5) if top else []) or facts["templates"]
            lines = [line for s in record["services"] for t, line in self.recent_lines.get(s, ())
                     if t >= record["onset"] - 60]
            suspicious = [x for x in lines if injection.heuristic_hit(x)]
            others = [t["sample"] for t in templates]
            flagged, hits = injection.scan(suspicious + others, self.llm.guard() if self.llm else None)
            record["ranked"] = ranked
            record["templates"] = [{**t, "sample": self.redactor.text(t["sample"])} for t in templates]
            record["injection"] = {"flag": flagged, "lines": [self.redactor.text(h) for h in hits[:5]]}
            query = f"{top} {' '.join(a['service'] + ' ' + a['signal'] for a in record['alerts'])} " \
                    f"{' '.join(t['sample'] for t in templates[:2])}"
            matches = similar.search(self.store, self.llm, query)
            record["similar"] = [{k: m[k] for k in ("id", "title", "text", "source", "similarity")} for m in matches]
            pack = evidence_pack.build(record, ranked, self.deps, templates, matches, self.redactor)
            record["redaction"] = dict(self.redactor.counts)
            return pack

    def set_root(self, iid: str, root: str) -> None:
        incident = self.correlator.incidents.get(iid)
        if not incident or not root:
            return
        incident.root = root
        # the baseline follows the route that exercises the root component
        with self.edit(iid) as record:
            record["baseline"] = [list(s) for s in self.verifier.baseline(root, record["onset"])]

    def _context(self, iid: str, target: str) -> risk_guard.Context:
        record = self.record(iid)
        top = ((record.get("rca") or {}).get("hypotheses") or [{}])[0]
        self.inventory = self.inventory or self.host.inventory()
        return risk_guard.Context(
            inventory=self.inventory, dependents=self.deps.dependents(target),
            user_facing=self.deps.user_facing(target), confidence=top.get("confidence", 0.0),
            injection_flag=bool((record.get("injection") or {}).get("flag")),
            budget_used=self.budget.used(), run_mode=self.mode)

    def assess(self, iid: str, step: dict):
        spec = self.registry.get(step["action"])
        context = self._context(iid, step["target"])
        verdict = risk_guard.assess(step["action"], step["target"], step["params"], context, spec)
        dry_run = ""
        if verdict.decision != "REJECT":
            try:
                dry_run = spec.plan(step["target"], step["params"])
            except Exception as exc:
                dry_run = f"dry run unavailable: {type(exc).__name__}"
        return verdict, dry_run

    def hard_reject(self, iid: str, step: dict) -> str:
        self.inventory = {**self.inventory, **self.host.inventory()}
        return risk_guard.hard_reject(step["action"], step["target"], step.get("params", {}),
                                      self._context(iid, step["target"]), self.registry.get(step["action"]))

    def quarantine_needs_approval(self, iid: str, target: str) -> str:
        if self.mode == "Review":
            return "run mode is Review"
        return risk_guard.quarantine_needs_approval(target, self._context(iid, target))

    def suggest_reason(self, iid: str, target: str) -> str:
        if self.mode == "ReadOnly":
            return "run mode is ReadOnly"
        return self.budget.blocked(iid, target)

    def mute(self, service: str) -> None:
        self.correlator.muted.add(service)

    def finish(self, iid: str, resolved: bool) -> None:
        incident = self.correlator.incidents.get(iid)
        with self.edit(iid) as record:
            record["phase"] = "resolved" if resolved else "held"
        if incident:
            self.correlator.finish(incident, resolved)
            self.detector.calm(incident.services)

    # ---------------------------------------------------------------- approvals and commands
    def approval_id(self, iid: str, suffix: str) -> str:
        return f"{iid}.{self.record(iid).get('reopened', 0)}.{suffix}"

    def request_approval(self, approval_id: str, iid: str, step: dict) -> None:
        record = self.record(iid)
        history = record.get("plan_history") or [{}]
        entry = history[-1] if history[-1].get("action") == step["action"] else {}
        dry_run = entry.get("dry_run") or self.registry.get(step["action"]).plan(step["target"], step["params"])
        evidence = [e["text"] for e in list(record["evidence"].values())[:4]]
        data = {"action": step["action"], "target": step["target"], "dry_run": dry_run,
                "reasons": entry.get("reasons") or [step.get("rationale", "")], "score": entry.get("score"),
                "evidence": evidence, "untrusted": bool((record.get("injection") or {}).get("flag"))}
        data = self.redactor.deep(data)
        if self.store.create_approval(approval_id, iid, self.settings.approval_ttl_s, data):
            self.audit(iid, "APPROVAL_REQUESTED", payload={
                "summary": f"{step['action']} on {step['target']}", "approval_id": approval_id})
        if self.store.claim_notification(approval_id):
            self.notifier.send(approval_card(iid, data, self.settings.approval_ttl_s), approval_id)

    def resolve_approval(self, approval_id: str, approve: bool, by: str, channel: str) -> bool:
        found = self.store.approval(approval_id)
        if not found or not self.store.decide(approval_id, "approved" if approve else "denied", by, channel):
            return False
        self.jobs.put((0, found["incident_id"], Command(resume={"approved": approve, "by": by, "channel": channel})))
        return True

    def _timeouts(self):
        for item in self.store.expired():
            if self.store.decide(item["id"], "timed_out", "timeout", "-"):
                self.jobs.put((0, item["incident_id"],
                               Command(resume={"approved": False, "timeout": True, "channel": "timeout"})))

    def warn(self, iid: str) -> None:
        record = self.record(iid)
        top = ((record.get("rca") or {}).get("hypotheses") or [{}])[0]
        attempts = "\n".join(f"  {n}. {a['action']} {a['target']}: {a['result']}"
                             f" p={(a.get('report') or {}).get('p_value')}"
                             for n, a in enumerate(record.get("attempts_log", []), 1)) or "  none"
        release = f"\nRelease with: sentinel release {record.get('root')}" if record["status"] == "QUARANTINED" else ""
        self.notifier.send(f"WARNING: human required\nIncident {iid}: {record['status']}\n"
                           f"Suspected cause: {record.get('root')} ({record.get('symptom')}, "
                           f"confidence {top.get('confidence', 0):.2f})\nAttempts:\n{attempts}{release}")

    def release(self, component: str, by: str) -> list[str]:
        back = self.registry.get("quarantine").release(component)
        self.correlator.muted.discard(component)
        self.audit("-", "RELEASED", f"human:{by}", {"summary": f"{component} released from quarantine",
                                                     "containers": back})
        return back

    def set_mode(self, mode: str, by: str) -> bool:
        if mode not in MODES:
            return False
        self.mode = mode
        if mode == "Autonomous":
            self.budget.failed_in_a_row = 0
        self.audit("-", "MODE_CHANGED", f"human:{by}", {"summary": f"run mode set to {mode}"})
        return True

    def reset(self, by: str) -> None:
        """Back to a clean slate between demo runs. History and the audit log stay."""
        for item in self.store.approvals("pending"):
            self.resolve_approval(item["id"], False, by, "reset")
        for service, entry in self.host.inventory().items():
            if entry.get("quarantined"):
                self.release(service, by)
        with self.lock:
            self.correlator.clear()
        self.budget.reset()
        # forget what was learned during faults: detectors, log templates, probe samples, deploy history
        self.detector, self.forecast, self.logs = new_detector(), MemoryForecast(), LogWatcher(self.settings.warmup_s)
        self.probes.data.clear()
        for memory in (self.deploys, self.images, self.env.previous_tag, self.history, self.recent_lines,
                       self.restarts, self.down_streak, self.tte):
            memory.clear()
        self.mode = "Autonomous"
        self.audit("-", "MODE_CHANGED", f"human:{by}", {"summary": "reset: budget, breaker and memory cleared"})

    def command(self, command: dict) -> bool:
        kind, data, by = command.get("kind"), command.get("data") or {}, command.get("by", "dashboard")
        if kind in ("approve", "deny"):
            return self.resolve_approval(data.get("approval_id", ""), kind == "approve", by, command.get("channel", "dashboard"))
        if kind == "release" and data.get("component") in APP_SERVICES:
            return bool(self.release(data["component"], by))
        if kind == "mode":
            return self.set_mode(data.get("mode", ""), by)
        if kind == "reset":
            if data.get("stats"):                       # evaluation runs start from the same knowledge
                self.store.run("DELETE FROM action_stats")
                self.store.run("DELETE FROM kb_docs")
                seed(self.store, self.llm)
            self.reset(by)
            return True
        return False

    # ---------------------------------------------------------------- driving the graph
    def drive(self, iid: str, payload) -> None:
        config = {"configurable": {"thread_id": iid}, "recursion_limit": 80}
        if isinstance(payload, Command) and not self.graph.get_state(config).interrupts:
            return                                    # nothing is waiting for this answer
        self.busy = iid
        try:
            self.graph.invoke(payload, config)
        except Exception as exc:
            log.exception("graph failed for %s", iid)
            with self.edit(iid) as record:
                record["status"] = "ESCALATED"
            self.audit(iid, "ESCALATED", payload={"summary": f"internal error: {type(exc).__name__}"})
            self.finish(iid, resolved=False)
            self.warn(iid)
        finally:
            self.busy = ""

    def work(self, stop: threading.Event) -> None:
        """One remediation at a time: no parallel changes while an incident is being worked."""
        waiting: list = []
        while not stop.is_set():
            try:
                waiting.append(self.jobs.get(timeout=0.5))
            except queue.Empty:
                pass
            ready = [j for j in waiting if j[0] <= time.time()]
            if ready:
                job = ready[0]
                waiting.remove(job)
                self.drive(job[1], job[2])

    def drain(self) -> None:
        """Run every queued job now, ignoring settle delays. Used by tests."""
        while not self.jobs.empty():
            _, iid, payload = self.jobs.get()
            self.drive(iid, payload)

    def recover(self) -> None:
        """After a restart: re-attach open incidents; approvals live on in the checkpointer."""
        for record in self.store.incidents():
            if record.get("phase") != "active":
                continue
            incident = Incident(record["id"], record["opened"], record["onset"], status=record["status"],
                                phase="active", severity=record["severity"], last_alert=time.time(),
                                root=record.get("root", ""), started=True)
            incident.alerts = {fingerprint(Anomaly(**a)): Anomaly(**a) for a in record["alerts"]}
            self.correlator.incidents[incident.id] = incident
            pending = [a for a in self.store.approvals() if a["incident_id"] == record["id"]]
            if record["status"] != "AWAITING_APPROVAL":
                self.jobs.put((0, record["id"], None))        # continue from the last checkpoint
            elif pending and pending[0]["status"] != "pending":
                last = pending[0]
                self.jobs.put((0, record["id"], Command(resume={
                    "approved": last["status"] == "approved", "by": last["decided_by"],
                    "timeout": last["status"] == "timed_out", "channel": last["channel"]})))

    # ---------------------------------------------------------------- what the dashboard sees
    def snapshot(self) -> dict:
        services = {}
        for name in (*APP_SERVICES, CLOUD_SERVICE):
            entry = self.inventory.get(name)
            if not entry:
                continue
            series = {k: [round(v, 4) for _, v in q] for k, q in self.history.get(name, {}).items()}
            over = [s for s, v in series.items() if s in FLOORS and v and v[-1] > FLOORS[s][0] and name != CLOUD_SERVICE]
            state = "quarantined" if entry.get("quarantined") else "red" if entry["healthy"] == 0 or "error_rate" in over \
                else "amber" if over else "green"
            usual_mem = series.get("mem_pct") or []
            services[name] = {**entry, "state": state, "series": series,
                              "tte_s": round(self.tte[name]) if name in self.tte else None,
                              "rightsizing": rightsizing(usual_mem, series.get("cpu_pct") or [])}
        return {"ts": time.time(), "mode": self.mode, "budget": self.budget.snapshot(), "services": services,
                "edges": self.deps.edges(), "models": self.llm.available() if self.llm else {},
                "llm_stats": self.llm.stats if self.llm else {}, "redaction": dict(self.redactor.counts),
                "telegram": self.notifier.enabled, "busy": self.busy}


def new_detector() -> Detector:
    detector, cloud = Detector(), Series("latency_p95_ms")
    cloud.floor, cloud.mad_floor = CLOUD_FLOOR_MS, CLOUD_MAD_MS       # internet round trips are slower
    detector.series[(CLOUD_SERVICE, "latency_p95_ms")] = cloud
    return detector


def rightsizing(memory: list[float], cpu: list[float]) -> str:
    """A rough hint from recent p95 against the limit. Illustrative, not a cost model."""
    if len(memory) < 30 or len(cpu) < 30:
        return ""
    top_mem, top_cpu = sorted(memory)[int(len(memory) * 0.95)], sorted(cpu)[int(len(cpu) * 0.95)]
    if top_mem < 25 and top_cpu < 20:
        return f"p95 uses {top_mem:.0f}% memory and {top_cpu:.0f}% CPU of limit: could be smaller (illustrative)"
    if top_mem > 75 or top_cpu > 75:
        return f"p95 uses {top_mem:.0f}% memory and {top_cpu:.0f}% CPU of limit: little headroom (illustrative)"
    return ""


def approval_card(iid: str, data: dict, ttl: float) -> str:
    lines = [f"APPROVAL NEEDED  {iid}", f"{data['action']} on {data['target']}",
             "", "Dry run: " + data["dry_run"], "", "Why risky:", *[f"- {r}" for r in data["reasons"]],
             "", "Evidence:", *[f"- {e}" for e in data["evidence"]]]
    if data["untrusted"]:
        lines += ["", "!! UNTRUSTED CONTENT: the logs contain text that looks like injected instructions."]
    return "\n".join(lines + ["", f"No answer in {ttl / 60:.0f} minutes counts as Deny."])

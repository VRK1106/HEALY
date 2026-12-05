"""Fingerprint, deduplicate and merge anomalies so that many alerts become one incident."""
import hashlib
import time
import uuid
from dataclasses import dataclass, field

from ..config import USER_FACING
from ..detect.severity import ORDER, severity
from ..models import Anomaly
from .graph import Dependencies

DEDUPE_TTL_S = 60
MERGE_WINDOW_S = 180
REOPEN_WINDOW_S = 600
COOLDOWN_S = 30
HELD_QUIET_S = 60


def fingerprint(a: Anomaly) -> str:
    return hashlib.sha1(f"{a.service}|{a.signal}|{a.detail}".encode()).hexdigest()[:12]


@dataclass
class Incident:
    id: str
    opened: float
    onset: float
    status: str = "PENDING"        # PENDING until severity reaches warning
    phase: str = "pending"         # pending | active | held | resolved | closed
    severity: str = "info"
    alerts: dict[str, Anomaly] = field(default_factory=dict)
    raw_alerts: int = 0
    last_alert: float = 0.0
    root: str = ""
    resolved_at: float = 0.0
    reopened: int = 0
    started: bool = False          # a remediation run exists for it
    evidence: dict = field(default_factory=dict)

    @property
    def services(self) -> set[str]:
        return {a.service for a in self.alerts.values()}

    @property
    def signals(self) -> set[str]:
        return {a.signal for a in self.alerts.values()}

    def priority(self, deps: Dependencies) -> int:
        target = self.root or next(iter(sorted(self.services)), "")
        return ((ORDER[self.severity] + 1) * (1 + len(deps.dependents(target)))
                * (2 if self.services & USER_FACING else 1))


class Correlator:
    def __init__(self, deps: Dependencies):
        self.deps = deps
        self.incidents: dict[str, Incident] = {}
        self.cooldown: dict[str, float] = {}
        self.muted: set[str] = set()      # quarantined services

    def _related(self, incident: Incident, service: str) -> bool:
        return any(self.deps.adjacent(service, s) for s in incident.services)

    def add(self, a: Anomaly, now: float | None = None) -> tuple[Incident | None, str]:
        """Returns (incident, event) where event is '', 'opened', 'reopened' or 'new_alert'."""
        now = now or time.time()
        if a.service in self.muted or now < self.cooldown.get(a.service, 0):
            return None, ""
        key = fingerprint(a)
        live = [i for i in self.incidents.values()
                if i.phase in ("pending", "active", "held") and now - i.last_alert <= MERGE_WINDOW_S]
        related = sorted((i for i in live if key in i.alerts or self._related(i, a.service)),
                         key=lambda i: (not i.started, key not in i.alerts, i.opened))
        target = related[0] if related else None
        flapped = next((i for i in self.incidents.values() if i.phase == "resolved" and i.root == a.service
                        and now - i.resolved_at <= REOPEN_WINDOW_S), None)
        if flapped and not (target and target.started):
            target = self._reopen(flapped, a)
        if target is None:
            target = Incident(id=f"inc-{uuid.uuid4().hex[:8]}", opened=now, onset=a.onset)
            self.incidents[target.id] = target
        # an alert that links clusters nobody is working on yet joins them into one
        for other in related:
            if other is not target and not other.started:
                self._absorb(target, other)
        target.raw_alerts += 1
        target.last_alert = now
        known = target.alerts.get(key)
        fresh = known is None or now - known.ts > DEDUPE_TTL_S
        if known:
            a.onset, a.evidence_id, a.z = known.onset, known.evidence_id, max(a.z, known.z)
        target.alerts[key] = a
        target.onset = min(target.onset, a.onset)
        self._grade(target)
        if target.phase == "pending" and ORDER[target.severity] >= ORDER["warning"]:
            target.phase, target.opened, target.status = "active", now, "DETECTED"
            return target, "reopened" if target.reopened else "opened"
        return target, "new_alert" if fresh and target.phase == "active" else ""

    def _reopen(self, incident: Incident, a: Anomaly) -> Incident:
        incident.alerts, incident.evidence = {}, {}
        incident.phase, incident.severity, incident.onset = "pending", "info", a.onset
        incident.started = False
        incident.reopened += 1
        return incident

    def _absorb(self, target: Incident, other: Incident) -> None:
        for key, alert in other.alerts.items():
            target.alerts.setdefault(key, alert)
        target.evidence.update(other.evidence)
        target.raw_alerts += other.raw_alerts
        target.onset = min(target.onset, other.onset)
        self.incidents.pop(other.id, None)
        self._grade(target)

    def _grade(self, incident: Incident) -> None:
        level = severity(incident.signals)
        if ORDER[level] > ORDER[incident.severity]:
            incident.severity = level

    def finish(self, incident: Incident, resolved: bool, now: float | None = None) -> None:
        now = now or time.time()
        if resolved:
            incident.phase, incident.resolved_at = "resolved", now
            for service in incident.services:
                self.cooldown[service] = now + COOLDOWN_S
        else:
            incident.phase, incident.last_alert = "held", now    # keeps absorbing, no second run

    def expire(self, now: float | None = None) -> list[Incident]:
        now = now or time.time()
        done = []
        for i in list(self.incidents.values()):
            if i.phase == "held" and now - i.last_alert > HELD_QUIET_S:
                i.phase = "closed"
                done.append(i)
            elif i.phase == "pending" and now - i.last_alert > MERGE_WINDOW_S:
                del self.incidents[i.id]
        return done

    def clear(self) -> None:
        self.incidents.clear()
        self.cooldown.clear()
        self.muted.clear()

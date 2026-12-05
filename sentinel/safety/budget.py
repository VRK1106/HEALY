"""Action budget and circuit breaker."""
import time
from collections import deque

GLOBAL_LIMIT = 5
GLOBAL_WINDOW_S = 600
PER_COMPONENT_PER_INCIDENT = 3
BREAKER_FAILURES = 3


class Budget:
    def __init__(self):
        self.actions: deque[float] = deque()
        self.per_incident: dict[tuple[str, str], int] = {}
        self.failed_in_a_row = 0

    def used(self, now: float | None = None) -> int:
        now = now or time.time()
        while self.actions and now - self.actions[0] > GLOBAL_WINDOW_S:
            self.actions.popleft()
        return len(self.actions)

    def blocked(self, incident: str, component: str, now: float | None = None) -> str:
        if self.breaker_open:
            return "circuit breaker open: last 3 incidents failed verification"
        if self.used(now) >= GLOBAL_LIMIT:
            return f"global budget spent: {GLOBAL_LIMIT} actions in {GLOBAL_WINDOW_S // 60} minutes"
        if self.per_incident.get((incident, component), 0) >= PER_COMPONENT_PER_INCIDENT:
            return f"component budget spent: {PER_COMPONENT_PER_INCIDENT} actions on {component}"
        return ""

    def spend(self, incident: str, component: str, now: float | None = None) -> None:
        self.actions.append(now or time.time())
        key = (incident, component)
        self.per_incident[key] = self.per_incident.get(key, 0) + 1

    def outcome(self, verified: bool) -> None:
        self.failed_in_a_row = 0 if verified else self.failed_in_a_row + 1

    @property
    def breaker_open(self) -> bool:
        return self.failed_in_a_row >= BREAKER_FAILURES

    def snapshot(self) -> dict:
        return {"used": self.used(), "limit": GLOBAL_LIMIT, "breaker_open": self.breaker_open,
                "failed_in_a_row": self.failed_in_a_row}

    def reset(self) -> None:
        self.actions.clear()
        self.per_incident.clear()
        self.failed_in_a_row = 0

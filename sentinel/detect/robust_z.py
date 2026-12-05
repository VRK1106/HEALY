"""Robust z-score (median/MAD) with a persistence filter and absolute floors."""
from collections import deque
from statistics import median

Z_LIMIT = 3.5
PERSIST = 3
WINDOW_S = 300
MIN_SAMPLES = 12
# signal -> (absolute floor that must be crossed, MAD floor)
FLOORS = {
    "latency_p95_ms": (300.0, 5.0),
    "error_rate": (0.02, 0.005),
    "cpu_pct": (85.0, 5.0),
    "mem_pct": (85.0, 2.0),
}


def robust_z(x: float, window: list[float], mad_floor: float) -> float:
    med = median(window)
    mad = max(median(abs(v - med) for v in window), mad_floor)
    return 0.6745 * (x - med) / mad


class Series:
    def __init__(self, signal: str):
        self.floor, self.mad_floor = FLOORS[signal]
        self.baseline: deque[tuple[float, float]] = deque()
        self.streak: list[float] = []   # timestamps of consecutive flagged samples

    def push(self, ts: float, value: float, frozen: bool = False) -> tuple[bool, float]:
        """Returns (persistently anomalous, z). Samples over the floor never enter the baseline."""
        while self.baseline and ts - self.baseline[0][0] > WINDOW_S:
            # keep enough history to judge against, even through a long incident
            if len(self.baseline) <= MIN_SAMPLES:
                break
            self.baseline.popleft()
        if len(self.baseline) < MIN_SAMPLES:
            self.baseline.append((ts, value))
            return False, 0.0
        z = robust_z(value, [v for _, v in self.baseline], self.mad_floor)
        if value > self.floor and z > Z_LIMIT:
            self.streak.append(ts)
        else:
            self.streak = []
            if value <= self.floor and not frozen:
                self.baseline.append((ts, value))
        return len(self.streak) >= PERSIST, z

    @property
    def onset(self) -> float:
        return self.streak[0] if self.streak else 0.0


class Detector:
    def __init__(self):
        self.series: dict[tuple[str, str], Series] = {}

    def push(self, service: str, signal: str, ts: float, value: float,
             frozen: bool = False) -> tuple[bool, float, float]:
        series = self.series.setdefault((service, signal), Series(signal))
        flagged, z = series.push(ts, value, frozen)
        return flagged, z, series.onset

    def baseline_median(self, service: str, signal: str) -> float | None:
        series = self.series.get((service, signal))
        return median(v for _, v in series.baseline) if series and series.baseline else None

    def calm(self, services: set[str]) -> None:
        for (service, _), series in self.series.items():
            if service in services:
                series.streak = []

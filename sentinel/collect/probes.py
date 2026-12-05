"""Service metrics from /metrics and raw per-request samples from synthetic probes."""
import threading
import time
from collections import deque

import httpx
from prometheus_client.parser import text_string_to_metric_families

KEEP_S = 1800


def parse_metrics(text: str) -> dict:
    """Cumulative totals: requests, server errors and latency buckets, summed over routes."""
    total = errors = 0.0
    buckets: dict[float, float] = {}
    for family in text_string_to_metric_families(text):
        for s in family.samples:
            if s.name == "http_requests_total":
                total += s.value
                errors += s.value if s.labels.get("code", "").startswith("5") else 0
            elif s.name == "http_request_duration_seconds_bucket":
                bound = float(s.labels["le"])
                buckets[bound] = buckets.get(bound, 0) + s.value
    return {"total": total, "errors": errors, "buckets": buckets}


def quantile(buckets: dict[float, float], q: float) -> float:
    """Prometheus-style linear interpolation inside the bucket, in seconds."""
    bounds = sorted(buckets)
    count = buckets[bounds[-1]] if bounds else 0
    if count <= 0:
        return 0.0
    rank, lower, below = q * count, 0.0, 0.0
    for bound in bounds:
        if buckets[bound] >= rank:
            if bound == float("inf"):
                return lower
            inside = buckets[bound] - below
            return lower + (bound - lower) * ((rank - below) / inside if inside else 1)
        lower, below = bound, buckets[bound]
    return lower


class MetricsScraper:
    def __init__(self):
        self.previous: dict[str, dict] = {}
        self.client = httpx.Client(timeout=3)

    def sample(self, replicas) -> dict | None:
        """Merged interval figures across replicas: p95_ms, error_rate, request count."""
        total = errors = 0.0
        merged: dict[float, float] = {}
        for r in replicas:
            if not r.ip:
                continue
            try:
                now = parse_metrics(self.client.get(f"http://{r.ip}:8000/metrics").raise_for_status().text)
            except (httpx.HTTPError, ValueError):
                continue
            before = self.previous.get(r.id)
            self.previous[r.id] = now
            if not before or now["total"] < before["total"]:
                continue
            total += now["total"] - before["total"]
            errors += now["errors"] - before["errors"]
            for bound, value in now["buckets"].items():
                merged[bound] = merged.get(bound, 0) + value - before["buckets"].get(bound, 0)
        if total < 3:
            return None
        return {"p95_ms": quantile(merged, 0.95) * 1000, "error_rate": errors / total, "count": total}


class ProbeBuffer:
    """Ring buffer of (timestamp, latency_ms, is_error) per target. Verification compares these."""

    def __init__(self):
        self.data: dict[str, deque] = {}
        self.lock = threading.Lock()
        self.client = httpx.Client(timeout=8)

    def add(self, target: str, latency_ms: float, error: bool, ts: float | None = None):
        ts = ts or time.time()
        with self.lock:
            q = self.data.setdefault(target, deque())
            q.append((ts, latency_ms, error))
            while q and ts - q[0][0] > KEEP_S:
                q.popleft()

    def fire(self, target: str, url: str) -> tuple[float, bool]:
        start = time.perf_counter()
        try:
            error = self.client.get(url).status_code >= 400
        except httpx.HTTPError:
            error = True
        took = (time.perf_counter() - start) * 1000
        self.add(target, took, error)
        return took, error

    def window(self, target: str, start: float, end: float) -> list[tuple[float, bool]]:
        with self.lock:
            return [(lat, err) for ts, lat, err in self.data.get(target, ()) if start <= ts <= end]


def classify_cloud(first_ms: float, retries: list[float], slow_ms: float = 1500) -> str:
    """A slow first probe followed by fast ones is the free tier waking up, not an outage."""
    if first_ms < slow_ms:
        return "OK"
    return "COLD_START" if retries and all(r < slow_ms for r in retries) else "SLOW"

"""Client-side load balancing: latency-aware choice across all replicas behind a DNS name."""
import random
import socket
import threading
import time

import httpx

EXPLORE = 0.03      # share of requests sent to a random replica, so a recovered one is noticed
DECAY = 0.3         # EWMA weight of the newest sample
REFRESH_S = 2.0


class NoReplicas(Exception):
    """The name resolves to nothing: the dependency is gone (scaled to zero or quarantined)."""


class Balancer:
    def __init__(self, host: str, port: int = 8000, timeout: float = 5.0, resolver=None):
        self.host, self.port = host, port
        self.resolver = resolver or self._resolve
        self.client = httpx.Client(timeout=timeout, limits=httpx.Limits(keepalive_expiry=2.0))
        self.stats: dict[str, list[float]] = {}   # ip -> [ewma_seconds, in_flight]
        self.lock = threading.Lock()
        self.refreshed = 0.0

    def _resolve(self) -> list[str]:
        try:
            infos = socket.getaddrinfo(self.host, self.port, socket.AF_INET, socket.SOCK_STREAM)
        except socket.gaierror:
            return []
        return sorted({i[4][0] for i in infos})

    def replicas(self) -> list[str]:
        now = time.monotonic()
        with self.lock:
            stale = now - self.refreshed >= REFRESH_S or not self.stats
        if stale:
            ips = self.resolver()
            with self.lock:
                self.refreshed = now
                self.stats = {ip: self.stats.get(ip, [0.0, 0]) for ip in ips}
        with self.lock:
            return list(self.stats)

    def pick(self, skip: set[str] = frozenset()) -> str:
        ips = [ip for ip in self.replicas() if ip not in skip]
        if not ips:
            raise NoReplicas(self.host)
        if random.random() < EXPLORE:
            return random.choice(ips)
        with self.lock:
            return min(ips, key=lambda ip: (self.stats[ip][0] * (self.stats[ip][1] + 1),
                                            self.stats[ip][1], random.random()))

    def request(self, method: str, path: str, **kwargs) -> httpx.Response:
        refused: set[str] = set()
        while True:
            ip = self.pick(refused)                      # NoReplicas once every address refused
            with self.lock:
                self.stats.setdefault(ip, [0.0, 0])[1] += 1
            start = time.perf_counter()
            failed = False
            try:
                return self.client.request(method, f"http://{ip}:{self.port}{path}", **kwargs)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                # nothing was sent, so another replica (a new one may not be listening yet) is safe to try
                failed = True
                refused.add(ip)
                self.refreshed = 0.0
            finally:
                took = time.perf_counter() - start
                with self.lock:
                    if ip in self.stats:
                        ewma, flying = self.stats[ip]
                        if not failed:
                            ewma = took if ewma == 0 else ewma * (1 - DECAY) + took * DECAY
                        self.stats[ip] = [ewma, max(0, flying - 1)]

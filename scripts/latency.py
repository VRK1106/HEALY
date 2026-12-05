"""Print latency quantiles of the demo order route."""
import sys
import time

import httpx

n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
out = []
with httpx.Client(timeout=10) as client:
    for _ in range(n):
        start = time.perf_counter()
        client.get("http://127.0.0.1:8000/api/order")
        out.append((time.perf_counter() - start) * 1000)
out.sort()
print({q: round(out[int(len(out) * q / 100) - 1]) for q in (50, 90, 95, 99, 100)})

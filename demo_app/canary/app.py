"""Small cloud workload that Sentinel probes and heals through the Render API."""
import os
import time

from fastapi import Header, HTTPException

from common.service import make_app

app, log = make_app("cloud-canary")
TOKEN = os.getenv("CHAOS_TOKEN", "")
STARTED = time.time()
_delay_ms = 0


@app.get("/")
def home():
    time.sleep(_delay_ms / 1000)
    return {"ok": True, "uptime_s": round(time.time() - STARTED)}


@app.post("/chaos/latency")
def latency(ms: int = 3000, x_chaos_token: str = Header(default="")):
    global _delay_ms
    # The canary is public on Render, so chaos needs a token whenever one is configured.
    if TOKEN and x_chaos_token != TOKEN:
        raise HTTPException(401, "bad chaos token")
    _delay_ms = min(max(ms, 0), 10_000)
    log.warning("latency fault set ms=%d", _delay_ms)
    return {"ok": True, "ms": _delay_ms}

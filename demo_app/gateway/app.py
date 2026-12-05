"""Public entry point of the demo shop. Also relays chaos toggles to every replica."""
import random
import socket

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from common.lb import Balancer, NoReplicas
from common.service import flag, flags, make_app

app, log = make_app("gateway")
orders = Balancer("orders")
SERVICES = ("orders", "inventory")


@app.get("/api/order")
def order(item: str = "widget"):
    shed = float(flag("gateway:shed") or 0)
    if shed and random.random() < shed:
        return JSONResponse({"error": "rate limited"}, status_code=429)
    try:
        reply = orders.request("POST", "/order", params={"item": item})
    except NoReplicas:
        return {"status": "degraded", "detail": "orders unavailable"}
    except httpx.HTTPError as exc:
        log.error("upstream orders failed %s", type(exc).__name__)
        return JSONResponse({"error": "orders unreachable"}, status_code=502)
    if reply.status_code >= 500:
        log.error("upstream orders returned status=%d", reply.status_code)
        return JSONResponse({"error": "orders failed"}, status_code=502)
    return reply.json()


@app.post("/chaos/loadgen/spike")
def spike(multiplier: float = 2.0, seconds: int = 40):
    flags().set("loadgen:multiplier", min(max(multiplier, 0.1), 5.0), ex=min(max(seconds, 1), 600))
    return {"ok": True}


@app.post("/chaos/reset")
def reset():
    store = flags()
    for key in store.scan_iter("chaos:*"):
        store.delete(key)
    store.delete("gateway:shed", "loadgen:multiplier")
    return {"ok": True, "replicas": {s: relay(s, "reset", {}) for s in SERVICES}}


@app.post("/chaos/{service}/{fault}")
def chaos(service: str, fault: str, request: Request):
    if service not in SERVICES or not fault.replace("_", "").isalnum():
        raise HTTPException(404, "unknown chaos target")
    return {"ok": True, "replicas": relay(service, fault, dict(request.query_params))}


def relay(service: str, fault: str, params: dict) -> int:
    try:
        infos = socket.getaddrinfo(service, 8000, socket.AF_INET, socket.SOCK_STREAM)
    except socket.gaierror:
        return 0
    ips = sorted({i[4][0] for i in infos})
    # Resource faults start in one process only; shared faults are idempotent anyway.
    if fault == "cpu":
        ips = ips[:1]
    for ip in ips:
        try:
            httpx.post(f"http://{ip}:8000/chaos/{fault}", params=params, timeout=10).raise_for_status()
        except httpx.HTTPError as exc:
            raise HTTPException(502, f"{service} rejected chaos {fault}: {exc}") from exc
    return len(ips)

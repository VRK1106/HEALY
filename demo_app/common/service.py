"""Shared base for demo services: /metrics, /healthz, logs, heartbeat, chaos flags."""
import logging
import os
import sys
import threading
import time
import uuid

import redis
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

BUCKETS = (.005, .01, .025, .05, .075, .1, .15, .2, .3, .4, .5, .75, 1, 1.5, 2, 3, 5, 10)
REQUESTS = Counter("http_requests_total", "Requests", ["route", "code"])
LATENCY = Histogram("http_request_duration_seconds", "Latency", ["route"], buckets=BUCKETS)
QUIET = ("/metrics", "/healthz", "/chaos")


def setup_logging(name: str) -> logging.Logger:
    logging.basicConfig(stream=sys.stdout, level=logging.INFO,
                        format="%(levelname)s %(name)s %(message)s", force=True)
    for noisy in ("httpx", "httpcore", "uvicorn.access"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return logging.getLogger(name)


def flags() -> redis.Redis:
    """Redis holds feature flags and the sticky faults that survive a restart."""
    return redis.Redis(host=os.getenv("REDIS_HOST", "redis"), decode_responses=True,
                       socket_timeout=0.5, socket_connect_timeout=0.5)


def flag(key: str) -> str | None:
    try:
        return flags().get(key)
    except redis.RedisError:
        return None


def make_app(name: str) -> tuple[FastAPI, logging.Logger]:
    log = setup_logging(name)
    app = FastAPI(title=name)

    @app.middleware("http")
    async def observe(request: Request, call_next):
        path = request.url.path
        if path.startswith(QUIET):
            return await call_next(request)
        start = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception as exc:  # the demo must record crashes as 500s
            log.error("unhandled exception %s: %s", type(exc).__name__, exc)
            response = JSONResponse({"error": type(exc).__name__}, status_code=500)
        took = time.perf_counter() - start
        route = request.scope.get("route")
        route_path = route.path if route else "other"
        LATENCY.labels(route_path).observe(took)
        REQUESTS.labels(route_path, str(response.status_code)).inc()
        level = logging.ERROR if response.status_code >= 500 else logging.INFO
        log.log(level, "request route=%s status=%d ms=%d id=%s", route_path,
                response.status_code, took * 1000, uuid.uuid4())
        return response

    @app.get("/metrics")
    def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "service": name}

    def heartbeat():
        while True:
            log.info("heartbeat ok service=%s", name)
            time.sleep(5)

    threading.Thread(target=heartbeat, daemon=True).start()
    return app, log

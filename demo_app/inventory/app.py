"""Inventory service. BUILD_VARIANT=bad is the broken release used by scenario S4."""
import hashlib
import os
import random
import threading
import time

import psycopg
from fastapi.responses import JSONResponse

from common.service import flag, flags, make_app

app, log = make_app("inventory")
DSN = os.getenv("DATABASE_URL", "postgresql://stock:stock@postgres:5432/shop")
VARIANT = os.getenv("BUILD_VARIANT", "good")
WORK_ITERATIONS = int(os.getenv("WORK_ITERATIONS", "130000"))
_burning = threading.Event()


def _work(iterations: int) -> None:
    hashlib.pbkdf2_hmac("sha256", b"stock", b"salt", iterations)


@app.post("/reserve")
def reserve(item: str = "widget"):
    if flag("chaos:inventory:poison"):
        time.sleep(2)
        if random.random() < 0.3:
            log.error("reservation failed: stock ledger rejected write")
            return JSONResponse({"error": "reservation failed"}, status_code=500)
    if VARIANT == "bad":
        log.error("Traceback KeyError: 'sku_v2' while reserving item=%s", item)
        return JSONResponse({"error": "KeyError"}, status_code=500)
    _work(WORK_ITERATIONS)
    try:
        with psycopg.connect(DSN, connect_timeout=3) as conn:
            conn.execute("SELECT 1")
    except psycopg.OperationalError as exc:
        log.error("database connect failed: %s", str(exc).strip().splitlines()[-1][:160])
        return JSONResponse({"error": "database unavailable"}, status_code=503)
    return {"status": "ok", "item": item, "build": VARIANT}


def _burn():
    while _burning.is_set():
        _work(50_000)


@app.post("/chaos/cpu")
def cpu(threads: int = 2):
    """Two busy threads inside a CPU-limited container (this process only)."""
    if not _burning.is_set():
        _burning.set()
        for _ in range(min(max(threads, 1), 8)):
            threading.Thread(target=_burn, daemon=True).start()
    log.warning("background compaction started")
    return {"ok": True}


@app.post("/chaos/poison")
def poison():
    flags().set("chaos:inventory:poison", "1")
    return {"ok": True}


@app.post("/chaos/reset")
def reset():
    _burning.clear()
    return {"ok": True}


log.info("inventory starting build=%s", VARIANT)

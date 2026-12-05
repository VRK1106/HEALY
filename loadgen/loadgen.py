"""Steady, gently varying traffic against the gateway."""
import math
import os
import random
import time
from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore

import httpx
import redis

TARGET = os.getenv("TARGET", "http://gateway:8000/api/order")
BASE_RPS = float(os.getenv("BASE_RPS", "6"))
store = redis.Redis(host=os.getenv("REDIS_HOST", "redis"), decode_responses=True, socket_timeout=0.5)
client = httpx.Client(timeout=8)
slots = BoundedSemaphore(32)


def one():
    try:
        client.get(TARGET, params={"item": random.choice(["widget", "gadget", "gizmo"])})
    except httpx.HTTPError:
        pass
    finally:
        slots.release()


def main():
    print(f"loadgen start rps={BASE_RPS}", flush=True)
    with ThreadPoolExecutor(32) as pool:
        while True:
            try:
                multiplier = float(store.get("loadgen:multiplier") or 1)
            except redis.RedisError:
                multiplier = 1.0
            rps = BASE_RPS * multiplier * (1 + 0.25 * math.sin(time.time() / 47))
            if slots.acquire(blocking=False):
                pool.submit(one)
            time.sleep(random.uniform(0.6, 1.4) / rps)


if __name__ == "__main__":
    main()

"""One task runner for the Makefile and for machines without make: python -m scripts.tasks <task>."""
import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent


def env_value(name: str, default: str) -> str:
    if os.getenv(name):
        return os.environ[name]
    dotenv = ROOT / ".env"
    if dotenv.exists():
        for line in dotenv.read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            value = value.split(" #")[0].strip()
            if key.strip() == name and value and not value.startswith("#"):
                return value
    return default


GATEWAY = env_value("GATEWAY_PUBLIC_URL", "http://127.0.0.1:8000")
CONTROL = env_value("CONTROL_PUBLIC_URL", "http://127.0.0.1:8080")
CANARY = env_value("CANARY_PUBLIC_URL", "http://127.0.0.1:8090")
TOKEN = env_value("CONTROL_TOKEN", "local-demo-token")


def compose(*args: str, tag: str | None = None) -> None:
    env = {**os.environ, **({"INVENTORY_TAG": tag} if tag else {})}
    subprocess.run(["docker", "compose", *args], cwd=ROOT, env=env, check=True)


def post(url: str, **kwargs) -> dict:
    reply = httpx.post(url, timeout=30, **kwargs)
    reply.raise_for_status()
    return reply.json()


def chaos(path: str, **params):
    return post(f"{GATEWAY}/chaos/{path}", params=params)


def command(kind: str, data: dict | None = None, by: str = "cli") -> bool:
    """Queue a command on the control plane and wait for the agent to acknowledge it."""
    cid = post(f"{CONTROL}/api/commands", json={"kind": kind, "data": data or {}, "by": by},
               headers={"Authorization": f"Bearer {TOKEN}"})["id"]
    for _ in range(60):
        status = httpx.get(f"{CONTROL}/api/commands/{cid}", timeout=10).json()
        if status["done"]:
            return bool(status["ok"])
        time.sleep(1)
    raise SystemExit("the agent did not acknowledge the command; is sentinel-core running?")


def canary_latency(ms: int):
    headers = {"X-Chaos-Token": env_value("CHAOS_TOKEN", "")}
    return post(f"{CANARY}/chaos/latency", params={"ms": ms}, headers=headers)


def build():
    compose("build", "inventory", "orders", "gateway", "canary", "sentinel-core")
    compose("build", "inventory", tag="bad")          # the broken release used by S4


def up():
    build()
    compose("up", "-d", "--no-build")


def reset(stats: bool = False):
    """Back to a clean baseline: faults off, one good inventory replica, original limits."""
    try:
        chaos("reset")
    except httpx.HTTPError as exc:
        print(f"chaos reset skipped: {exc}")
    compose("up", "-d", "--no-deps", "--no-build", "--force-recreate", "--scale", "inventory=1", "--scale", "orders=1",
            "inventory", "orders")
    try:
        canary_latency(0)
    except httpx.HTTPError as exc:
        print(f"canary reset skipped: {exc}")
    time.sleep(5)
    command("reset", {"stats": stats})


SCENARIOS = {
    "s0": ("Benign spike: load x2 for 40 s. Expect NO incident.",
           lambda: chaos("loadgen/spike", multiplier=2, seconds=40)),
    "s1": ("Two busy threads in inventory. Expect scale-out to 2 and PASS.", lambda: chaos("inventory/cpu")),
    "s2": ("orders leaks 5 MB/s. Expect restart and PASS.", lambda: chaos("orders/leak")),
    "s3": ("orders holds 95 database connections. Expect restart of orders.",
           lambda: chaos("orders/hold_conns", count=95)),
    "s3-sticky": ("S3 that survives a restart. Expect an approval for kill_idle_connections.",
                  lambda: chaos("orders/hold_conns", count=95, sticky=True)),
    "s4": ("Bad release of inventory. Expect rollback after approval.",
           lambda: compose("up", "-d", "--no-deps", "--no-build", "inventory", tag="bad")),
    "s5": ("Sticky poison flag. Expect 3 failed rungs, then quarantine.", lambda: chaos("inventory/poison")),
    "s6": ("Cloud canary latency 3000 ms. Expect a Render restart.", lambda: canary_latency(3000)),
    "inject": ("Planted prompt injection alongside S3.",
               lambda: (chaos("orders/inject"), chaos("orders/hold_conns", count=95))),
}


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("task")
    task = parser.parse_args(argv).task
    if task in ("build", "up", "reset"):
        {"build": build, "up": up, "reset": reset}[task]()
    elif task == "down":
        compose("down")
    elif task == "logs":
        compose("logs", "-f", "--tail", "50", "sentinel-core")
    elif task == "test":
        subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=ROOT, check=True)
    elif task.startswith("demo-") and task[5:] in SCENARIOS:
        text, run = SCENARIOS[task[5:]]
        print(f"{task[5:].upper()}: {text}\nWatch {CONTROL} (sign in with CONTROL_TOKEN to approve).")
        run()
    elif task == "demo":
        subprocess.run([sys.executable, "-m", "scripts.walkthrough"], cwd=ROOT, check=True)
    elif task == "eval":
        subprocess.run([sys.executable, "-m", "sentinel.eval.run_eval"], cwd=ROOT, check=True)
    else:
        raise SystemExit(f"unknown task {task}. Try: up down reset test logs eval demo "
                         + " ".join(f"demo-{s}" for s in SCENARIOS))


if __name__ == "__main__":
    main()

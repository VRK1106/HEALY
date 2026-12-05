"""Narrated demo: S0, S1, S4, S5, S6 against the running stack. You approve on the dashboard or phone."""
import time

from scripts import tasks
from sentinel.eval.run_eval import FINAL, api, new_incidents

STEPS = ("s0", "s1", "s4", "s5", "s6")


def follow(since: float, limit: float):
    seen = ""
    end = time.time() + limit
    while time.time() < end:
        for i in new_incidents(since):
            line = f"  {i['id']} {i['status']} root={i.get('root')} attempts={len(i.get('attempts_log', []))}"
            if line != seen:
                print(line, flush=True)
                seen = line
            if i["status"] in FINAL and i.get("postmortem"):
                print(f"  report: {tasks.CONTROL}/incidents/{i['id']}")
                return
        time.sleep(3)
    print("  no incident reached an end state" if seen else "  no incident (expected for S0)")


def main():
    if not api("/api/health")["online"]:
        raise SystemExit("run `make up` first")
    for name in STEPS:
        text, inject = tasks.SCENARIOS[name]
        print(f"\n== {name.upper()}: {text}\n  resetting, then 4.5 minutes of calm for a clean baseline", flush=True)
        tasks.reset()
        time.sleep(270 if name == "s6" else 150)
        input("  press Enter to inject the fault ")
        start = time.time()
        inject()
        follow(start, 150 if name == "s0" else 900)
    tasks.reset()


if __name__ == "__main__":
    main()

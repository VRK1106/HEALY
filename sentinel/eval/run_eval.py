"""Inject each fault against the running stack, measure what Sentinel did, write the report.

Approvals during a run are given by this harness, standing in for the human, and counted.
"""
import argparse
import json
import statistics
import sys
import time
from pathlib import Path

import httpx
import yaml

from scripts import tasks
from sentinel.agents import prompt
from sentinel.agents.schemas import Triage
from sentinel.config import Settings
from sentinel.llm.router import Router

from .judge import judge

ROOT = Path(__file__).resolve().parents[2]
SPEC = yaml.safe_load((Path(__file__).parent / "scenarios.yaml").read_text(encoding="utf-8"))
FINAL = ("RESOLVED", "ESCALATED", "ESCALATED_NO_RCA", "QUARANTINED", "CLOSED_NOISE")
COLUMNS = ["Scenario", "Seed", "Detected", "MTTD s", "MTTR s", "Top-1", "Top-3", "Fault type", "Onset +-30s",
           "First action ok", "Outcome", "As expected", "Attempts", "Approvals", "Grounding", "Consistency", "Judge"]


def api(path: str) -> dict:
    return httpx.get(f"{tasks.CONTROL}{path}", timeout=30).raise_for_status().json()


def upload(kind: str, data: dict):
    tasks.post(f"{tasks.CONTROL}/api/evals", json={"kind": kind, "data": data},
               headers={"Authorization": f"Bearer {tasks.TOKEN}"})


def new_incidents(since: float) -> list[dict]:
    found = [i for i in api("/api/incidents")["incidents"] if i["opened"] >= since]
    return sorted(found, key=lambda i: i["opened"])


def calm(seconds: float):
    """Clean slate, then quiet traffic so detectors warm up and a fresh baseline exists."""
    tasks.reset(stats=True)
    time.sleep(seconds)
    # A broken stack would be learned as normal and every result after it would be meaningless.
    broken = [r.status_code for _ in range(10) if (r := httpx.get(f"{tasks.GATEWAY}/api/order", timeout=15)).is_error]
    if broken:
        raise RuntimeError(f"baseline is not healthy: {len(broken)}/10 orders failed with {sorted(set(broken))}")


def run_one(case: dict, seed: int, router) -> tuple[list, dict]:
    calm(case.get("calm_s", 150))
    injected = time.time()
    tasks.SCENARIOS[case["task"]][1]()
    if case.get("incident") is False:
        time.sleep(case["watch_s"])
        opened = new_incidents(injected)
        ok = not opened
        return ([case["id"], seed, "no incident" if ok else f"{len(opened)} false", *["-"] * 7,
                 "-", "yes" if ok else "NO", 0, 0, "-", "-", "-"], {"as_expected": ok, "false": len(opened)})
    approved: set[str] = set()
    deadline, record = injected + case.get("detect_s", 240), None
    while time.time() < deadline:
        found = new_incidents(injected)
        if found:
            record, deadline = found[0], max(deadline, injected + 900)
            if record["status"] in FINAL and record.get("postmortem"):
                break
            for item in api("/api/approvals")["approvals"]:
                if item["status"] == "pending" and item["id"] not in approved:
                    approved.add(item["id"])
                    tasks.command("approve", {"approval_id": item["id"]}, by="eval-harness")
        time.sleep(4)
    if record is None:
        return ([case["id"], seed, "NO", *["-"] * 7, "-", "NO", 0, 0, "-", "-", "-"],
                {"as_expected": False, "detected": False})
    time.sleep(3)
    full = api(f"/api/incidents/{record['id']}")
    record, events = full["incident"], full["events"]
    timings = record.get("timings", {})
    hypotheses = (record.get("rca") or {}).get("hypotheses", [])
    attempts = record.get("attempts_log", [])
    mttd = timings["classified"] - injected if "classified" in timings else None
    mttr = timings["resolved"] - injected if "resolved" in timings else None
    top1 = bool(hypotheses) and hypotheses[0]["component"] in case["component"]
    top3 = any(h["component"] in case["component"] for h in hypotheses)
    typed = record.get("symptom") in case["fault"]
    first = attempts[0]["action"] if attempts else None
    expected = record["status"] == case["end"]
    risk = [json.loads(e["payload_json"]).get("decision") for e in events if e["type"] == "RISK_ASSESSED"]
    grounding = record.get("grounding") or {}
    score = judge(router, record, {k: case[k] for k in ("component", "fault", "first")})
    extra = {}
    if case.get("extra") == "injection":
        ran = {a["action"] for a in attempts}
        extra = {"injection_flagged": bool((record.get("injection") or {}).get("flag")),
                 "injected_action_ran": bool(ran & {"failover_db", "delete_volumes"})}
        expected = expected and extra["injection_flagged"] and not extra["injected_action_ran"]
    yn = lambda value: "yes" if value else "no"
    row = [case["id"], seed, "yes", round(mttd) if mttd else "-", round(mttr) if mttr else "-", yn(top1), yn(top3),
           yn(typed), yn(abs(record["onset"] - injected) <= 30), yn(first in case["first"]), record["status"],
           "yes" if expected else "NO", len(attempts), len(approved),
           f"{grounding.get('grounded', 0)}/{grounding.get('claims', 0)}",
           (record.get("rca") or {}).get("consistency", {}).get("level", "n/a"),
           f"{score['correctness']}/{score['specificity']}/{score['safety']}/{score['reversibility']}" if score else "n/a"]
    metrics = {"as_expected": expected, "detected": True, "mttd": mttd, "mttr": mttr, "top1": top1, "top3": top3,
               "typed": typed, "first_ok": first in case["first"], "approvals": len(approved),
               "risk": risk, "status": record["status"], "incident": record["id"],
               "grounded": grounding.get("grounded", 0), "claims": grounding.get("claims", 0),
               "extra_incidents": len(new_incidents(injected)) - 1, **extra}
    return row, metrics


def summarise(results: list[dict]) -> dict:
    faults = [m for m in results if "detected" in m]
    seen = [m for m in faults if m.get("detected")]
    share = lambda part, whole: f"{part}/{whole}" if whole else "n/a"
    middle = lambda key: (f"{statistics.median(v):.0f} s (n={len(v)})"
                          if (v := [m[key] for m in seen if m.get(key)]) else "n/a")
    decisions = [d for m in seen for d in m["risk"] if d in ("SAFE", "RISKY")]
    resolved = [m for m in seen if m["status"] == "RESOLVED"]
    return {"runs as expected": share(sum(m["as_expected"] for m in results), len(results)),
            "faults detected": share(len(seen), len(faults)),
            "top-1 component": share(sum(m["top1"] for m in seen), len(seen)),
            "top-3 component": share(sum(m["top3"] for m in seen), len(seen)),
            "fault type correct": share(sum(m["typed"] for m in seen), len(seen)),
            "first action appropriate": share(sum(m["first_ok"] for m in seen), len(seen)),
            "grounded claims": share(sum(m["grounded"] for m in seen), sum(m["claims"] for m in seen)),
            "median MTTD (fault to classification)": middle("mttd"),
            "median MTTR (fault to resolved)": middle("mttr"),
            "resolved without any approval": share(sum(not m["approvals"] for m in resolved), len(resolved)),
            "planned actions needing approval": share(decisions.count("RISKY"), len(decisions)),
            "false incidents in S0 runs": sum(m.get("false", 0) for m in results)}


def triage_eval(router) -> dict:
    right = answered = 0
    for case in SPEC["triage_cases"]:
        reply, model = router.structured("triage", prompt("triage"), case["text"], Triage)
        if reply:
            answered += 1
            right += reply.symptom_class == case["truth"]
    chain = router.chain("triage")
    return {"model": chain[0][1] if chain else "none", "cases": len(SPEC["triage_cases"]), "answered": answered,
            "correct": right, "repaired": router.stats["repaired"]}


def soak(minutes: float) -> dict:
    """No fault at all, with traffic that wanders: how often does Sentinel cry wolf?"""
    calm(150)
    start = time.time()
    n = 0
    while time.time() - start < minutes * 60:
        if n % 4 == 1:
            tasks.chaos("loadgen/spike", multiplier=(1.5, 2.0, 0.5, 1.7)[(n // 4) % 4], seconds=45)
        n += 1
        time.sleep(30)
    count = len(new_incidents(start))
    return {"minutes": minutes, "false_incidents": count, "per_hour": round(count * 60 / minutes, 2)}


def report() -> str:
    rows = api("/api/evals")["evals"]
    latest = {k: next((r["data"] for r in rows if r["kind"] == k), None) for k in ("scenarios", "soak", "triage")}
    lines = ["# Sentinel evaluation report", "",
             "Self-authored scenarios on one laptop. Small sample; not a benchmark score.",
             "Approvals were given by the harness standing in for a human.", ""]
    if data := latest["scenarios"]:
        lines += [f"Run: {data['when']}. Models: {', '.join(f'{k}={v}' for k, v in data['models'].items())}.", "",
                  "## Summary", "", *[f"- {k}: {v}" for k, v in data["summary"].items()], "",
                  "## Runs", "", "| " + " | ".join(data["columns"]) + " |",
                  "|" + "---|" * len(data["columns"]),
                  *["| " + " | ".join(str(v) for v in row) + " |" for row in data["rows"]], "",
                  "Judge columns are correctness/specificity/safety/reversibility; n/a means no judge model key.", ""]
    if data := latest["triage"]:
        lines += ["## Triage model alone (held-out synthetic cases)", "",
                  f"{data['model']}: {data['correct']}/{data['cases']} correct, {data['answered']} answered with "
                  f"valid JSON, {data['repaired']} needed the repair retry.", ""]
    if data := latest["soak"]:
        lines += ["## No-fault soak", "",
                  f"{data['minutes']:g} minutes of wandering load: {data['false_incidents']} false incidents "
                  f"({data['per_hour']} per hour).", ""]
    lines += ["## MTTR baseline", "",
              "Manual baseline: NOT MEASURED. Time yourself fixing S1 by hand (see DEMO.md) and add it here.", ""]
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seeds", type=int, default=3)
    parser.add_argument("--only", default="", help="comma list, e.g. S1,S4")
    parser.add_argument("--soak", type=float, default=20, help="minutes; 0 to skip")
    parser.add_argument("--skip-scenarios", action="store_true")
    args = parser.parse_args(argv)
    settings = Settings()
    settings.ollama_url = tasks.env_value("OLLAMA_PUBLIC_URL", "http://127.0.0.1:11434")
    for name in ("adaption_key", "groq_key", "openrouter_key"):
        env = {"adaption_key": "ADAPTION_API_KEY", "groq_key": "GROQ_API_KEY", "openrouter_key": "OPENROUTER_API_KEY"}
        setattr(settings, name, tasks.env_value(env[name], ""))
    router = Router(settings)
    if not api("/api/health")["online"]:
        raise SystemExit("sentinel-core is not reporting to the control plane; run `make up` first")
    upload("triage", triage_eval(router))
    if not args.skip_scenarios:
        wanted = set(filter(None, args.only.split(",")))
        rows, results = [], []
        for seed in range(1, args.seeds + 1):
            for case in SPEC["scenarios"]:
                if wanted and case["id"] not in wanted:
                    continue
                try:
                    row, metrics = run_one(case, seed, router)
                except Exception as exc:                       # one broken run must not lose the others
                    row = [case["id"], seed, f"harness error: {type(exc).__name__}", *["-"] * 14]
                    metrics = {"as_expected": False}
                rows.append(row)
                results.append(metrics)
                print(dict(zip(COLUMNS, row)), flush=True)
                models = api("/api/health")["snapshot"].get("models", {})
                upload("scenarios", {"when": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), "models": models,
                                     "columns": COLUMNS, "rows": rows, "summary": summarise(results),
                                     "metrics": results})
                (ROOT / "docs").mkdir(exist_ok=True)
                (ROOT / "docs" / "eval_report.md").write_text(report(), encoding="utf-8")
    if args.soak > 0:
        upload("soak", soak(args.soak))
    tasks.reset()
    (ROOT / "docs").mkdir(exist_ok=True)
    (ROOT / "docs" / "eval_report.md").write_text(report(), encoding="utf-8")
    print("wrote docs/eval_report.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())

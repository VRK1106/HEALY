"""Pick the next untried rung. History may reorder rungs; it can never add one."""
import hashlib
import json

from pydantic import TypeAdapter, ValidationError

from ..actions.registry import rung_key
from ..models import ActionName
from . import prompt
from .schemas import Plan

IN_REGISTRY = TypeAdapter(ActionName)
_cache: dict[tuple[str, str], tuple] = {}


def posterior(stats: list[dict], action: str) -> float:
    row = next((r for r in stats if r["action"] == action), None)
    s, f = (row["s"], row["f"]) if row else (0, 0)
    return (s + 1) / (s + f + 2)


def remaining(ladder: list[dict], tried: list[str], stats: list[dict]) -> list[dict]:
    left = [dict(r, score=round(posterior(stats, r["action"]), 3)) for r in ladder
            if rung_key(r["action"], r["target"]) not in tried]
    return sorted(left, key=lambda r: -r["score"])          # stable: ties keep ladder order


def run(router, pack: dict, rca: dict, ladder: list[dict], tried: list[str], stats: list[dict],
        incident: str) -> tuple[dict | None, list[dict]]:
    """(next step or None when the ladder is exhausted, model proposals rejected as unknown)."""
    left = remaining(ladder, tried, stats)
    if not left:
        return None, []
    top = rca["hypotheses"][0] if rca.get("hypotheses") else {}
    ask = {"rca": {k: top.get(k) for k in ("component", "fault_type", "confidence")}, "allowed_steps": left,
           "tried": tried, "logs": pack.get("templates", [])}
    key = (top.get("fault_type", ""), hashlib.sha1(json.dumps(ask, sort_keys=True).encode()).hexdigest())
    if key not in _cache:
        reply, model = router.structured("planner", prompt("planner"), json.dumps(ask), Plan, incident)
        if reply:
            _cache[key] = (reply.model_dump()["steps"], model)
    proposed, model = _cache.get(key, ([], "rules"))
    rejected = []
    for step in proposed:
        try:
            IN_REGISTRY.validate_python(step["action"])
        except ValidationError:
            rejected.append({"action": step["action"], "target": step["target"], "model": model})
    for step in proposed:
        match = next((r for r in left if r["action"] == step["action"] and r["target"] == step["target"]), None)
        if match:
            return {"action": match["action"], "target": match["target"], "params": step.get("params") or {},
                    "expected_effect": step.get("expected_effect", ""), "rationale": step.get("rationale", ""),
                    "source": model, "history_score": match["score"]}, rejected
    first = left[0]
    return {"action": first["action"], "target": first["target"], "params": {},
            "expected_effect": "verification against the pre-incident baseline passes",
            "rationale": f"next untried rung of the ladder (past success estimate {first['score']:.2f})",
            "source": "rules", "history_score": first["score"]}, rejected

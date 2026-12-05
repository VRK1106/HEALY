"""Deterministic SAFE / RISKY / REJECT. No model is consulted; the policy lives outside the LLM."""
from dataclasses import asdict, dataclass

from ..config import CLOUD_SERVICE, STATEFUL
from ..models import ACTIONS
from .budget import GLOBAL_LIMIT

RISKY_AT = 3
LOW_CONFIDENCE = 0.7


@dataclass
class Verdict:
    decision: str            # SAFE | RISKY | REJECT
    score: int
    reasons: list[str]

    def dict(self) -> dict:
        return asdict(self)


@dataclass
class Context:
    inventory: dict          # service -> {"replicas": n, "healthy": n, "control": bool}
    dependents: list[str]
    user_facing: bool
    confidence: float
    injection_flag: bool
    budget_used: int
    run_mode: str = "Autonomous"


def assess(action: str, target: str, params: dict, ctx: Context, spec) -> Verdict:
    """spec is the registry entry for the action (None when the action is unknown)."""
    reject = hard_reject(action, target, params, ctx, spec)
    if reject:
        return Verdict("REJECT", 0, [reject])
    score, reasons = spec.base, [f"base score of {action}: +{spec.base}"]

    def add(points: int, why: str):
        nonlocal score
        score += points
        reasons.append(f"{why}: +{points}")

    if target in STATEFUL:
        add(3, "stateful target")
    if not spec.reversible:
        add(3, "not reversible")
    if spec.data_loss:
        add(3, "data-loss risk")
    if ctx.dependents:
        add(min(len(ctx.dependents), 3), f"blast radius ({', '.join(ctx.dependents)})")
    if ctx.user_facing:
        add(1, "user-facing service")
    if spec.costs_money:
        add(2, "incurs cost")
    if ctx.confidence < LOW_CONFIDENCE:
        add(2, f"diagnosis confidence {ctx.confidence:.2f} below {LOW_CONFIDENCE}")
    if ctx.injection_flag:
        add(3, "prompt-injection flag in evidence")
    if ctx.budget_used > 0.8 * GLOBAL_LIMIT:
        add(2, "global action budget over 80% used")
    decision = "RISKY" if score >= RISKY_AT else "SAFE"
    if decision == "SAFE" and ctx.run_mode == "Review":
        decision = "RISKY"
        reasons.append("run mode is Review: every action needs approval")
    return Verdict(decision, score, reasons)


def hard_reject(action: str, target, params: dict, ctx: Context, spec) -> str:
    if action not in ACTIONS or spec is None:
        return f"action '{action}' is not in the registry"
    # An empty target must never mean "everything".
    if not isinstance(target, str) or not target.strip():
        return "empty target"
    if any(c in target for c in ",*? ") or len(target) > 64:
        return f"target '{target}' is not exactly one service"
    entry = ctx.inventory.get(target)
    if entry is None:
        return f"target '{target}' is not in the live labelled inventory"
    if entry.get("control"):
        return f"target '{target}' is a Sentinel control container"
    if (target == CLOUD_SERVICE) != action.startswith("render_"):
        return f"action '{action}' does not apply to '{target}'"
    if spec.targets and target not in spec.targets:
        return f"action '{action}' is not allowed on '{target}'"
    return spec.check(params)


def quarantine_needs_approval(target: str, ctx: Context) -> str:
    """After three verified failures quarantine runs alone, unless it could take out state."""
    entry = ctx.inventory.get(target, {})
    if target in STATEFUL:
        reason = "target is stateful"
        if entry.get("healthy", 0) <= 1:
            reason += " and is the last healthy replica"
        return reason
    return ""

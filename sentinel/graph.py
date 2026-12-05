"""The remediation state machine as a LangGraph graph, one thread per incident.

Approval nodes send first (idempotently, keyed on approval_id) and then interrupt(); execution lives
in a separate node, because a resumed node starts again from its first line.
"""
import time
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from .actions.base import ActionResult
from .actions.registry import rung_key
from .agents import investigator, planner, reporter, triage
from .config import CLOUD_SERVICE, MAX_ATTEMPTS
from .eval import grounding
from .kb import similar
from .safety import risk_guard

NO_RCA_CONFIDENCE = 0.4


class State(TypedDict, total=False):
    incident_id: str
    attempts: int
    tried: list[str]
    symptom: str
    decisive: bool
    noise: bool
    step: dict | None
    decision: str          # outcome of the last router-relevant node
    result: dict
    pre_action: list
    verdict: str
    reason: str


def actor(source: str) -> str:
    return "sentinel" if source == "rules" else f"llm:{source}"


class Nodes:
    def __init__(self, ctx):
        self.ctx = ctx

    # diagnosis
    def triage(self, state: State) -> dict:
        ctx, iid = self.ctx, state["incident_id"]
        facts = ctx.facts(iid)
        pack = ctx.build_pack(iid)
        found = triage.run(ctx.llm, facts, pack, iid)
        _, decisive, _ = triage.rules(facts)
        with ctx.edit(iid) as record:
            if record.get("reopened"):
                ctx.audit(iid, "REOPENED", payload={"summary": "same component alerted again; ladder continues",
                                                    "tried": state.get("tried", [])})
            record["triage"], record["symptom"], record["status"] = found, found["symptom_class"], "TRIAGED"
            record.setdefault("timings", {})["classified"] = time.time()
        ctx.audit(iid, "CLASSIFIED", actor(found["source"]),
                  {"summary": f"{found['symptom_class']} ({record['severity']})", **found})
        return {"symptom": found["symptom_class"], "decisive": decisive, "noise": found["is_noise"],
                "attempts": state.get("attempts", 0), "tried": state.get("tried", []), "step": None, "reason": ""}

    def close_noise(self, state: State) -> dict:
        self._close(state["incident_id"], "CLOSED_NOISE", "CLOSED_NOISE", "triage judged this harmless variation")
        self.ctx.finish(state["incident_id"], resolved=True)
        return {}

    def investigate(self, state: State) -> dict:
        ctx, iid = self.ctx, state["incident_id"]
        with ctx.edit(iid) as record:
            record["status"] = "INVESTIGATING"
        pack = ctx.build_pack(iid)
        facts = ctx.facts(iid)
        rca = investigator.run(ctx.llm, pack, facts, state["symptom"], state["decisive"], iid)
        with ctx.edit(iid) as record:
            totals = grounding.score(rca, record["evidence"])
            top = rca["hypotheses"][0] if rca["hypotheses"] else None
            root = top["component"] if top else (record["ranked"][0]["component"] if record.get("ranked") else "")
            record.update(rca=rca, grounding=totals, root=root, pack=pack)
        ctx.set_root(iid, root)
        confidence = top["confidence"] if top else 0.0
        ctx.audit(iid, "RCA_PRODUCED", actor(rca["source"]),
                  {"summary": f"root {root or 'unknown'} confidence {confidence:.2f}, "
                              f"grounding {totals['grounded']}/{totals['claims']}",
                   "hypotheses": rca["hypotheses"], "consistency": rca.get("consistency")})
        if not root or (confidence < NO_RCA_CONFIDENCE and not record.get("ranked")):
            return {"decision": "no_rca", "reason": "no candidate cause with enough confidence"}
        return {"decision": "plan"}

    # remediation
    def plan(self, state: State) -> dict:
        ctx, iid = self.ctx, state["incident_id"]
        with ctx.edit(iid) as record:
            record["status"] = "PLANNING"
        ladder = ctx.registry.ladder(state["symptom"], record["root"])
        step, rejected = planner.run(ctx.llm, record.get("pack", {}), record["rca"], ladder, state["tried"],
                                     ctx.store.action_stats(state["symptom"]), iid)
        for bad in rejected:
            ctx.audit(iid, "RISK_ASSESSED", payload={
                "summary": f"REJECT {bad['action']}: not in the registry", "decision": "REJECT", **bad})
            with ctx.edit(iid) as record:
                record.setdefault("rejected", []).append(bad)
        if step is None:
            return {"step": None, "decision": "exhausted",
                    "reason": f"ladder for {state['symptom']} is exhausted after {state['attempts']} failed attempt(s)"}
        ctx.audit(iid, "PLAN_PROPOSED", actor(step["source"]),
                  {"summary": f"{step['action']} on {step['target']}", **step})
        return {"step": step, "decision": "risk"}

    def risk(self, state: State) -> dict:
        ctx, iid, step = self.ctx, state["incident_id"], state["step"]
        key = rung_key(step["action"], step["target"])
        verdict, dry_run = ctx.assess(iid, step)
        rollback = "undo is available" if ctx.registry.get(step["action"]) else ""
        entry = {**step, **verdict.dict(), "dry_run": dry_run, "rollback": rollback, "ts": time.time()}
        with ctx.edit(iid) as record:
            record["status"] = "RISK_CHECK"
            record.setdefault("plan_history", []).append(entry)
        ctx.audit(iid, "RISK_ASSESSED", payload={
            "summary": f"{verdict.decision} score {verdict.score} for {step['action']} on {step['target']}",
            "decision": verdict.decision, "score": verdict.score, "reasons": verdict.reasons, "dry_run": dry_run})
        if verdict.decision == "REJECT":
            return {"decision": "reject", "tried": [*state["tried"], key]}
        blocked = ctx.suggest_reason(iid, step["target"])
        if blocked:
            return {"decision": "suggest", "reason": blocked}
        return {"decision": "approval" if verdict.decision == "RISKY" else "execute"}

    def approval(self, state: State) -> dict:
        ctx, iid, step = self.ctx, state["incident_id"], state["step"]
        key = rung_key(step["action"], step["target"])
        approval_id = ctx.approval_id(iid, f"{len(state['tried'])}")
        answer = self._ask(iid, approval_id, step)
        if answer.get("approved"):
            return {"decision": "execute"}
        with ctx.edit(iid) as record:
            record.setdefault("attempts_log", []).append(
                {"action": step["action"], "target": step["target"], "ts": time.time(),
                 "result": "TIMED_OUT" if answer.get("timeout") else "DENIED", "reasons": []})
        # skipped, not failed: the human chose not to run it
        return {"decision": "skip", "tried": [*state["tried"], key]}

    def _ask(self, iid: str, approval_id: str, step: dict) -> dict:
        ctx = self.ctx
        with ctx.edit(iid) as record:
            record["status"] = "AWAITING_APPROVAL"
        ctx.request_approval(approval_id, iid, step)
        answer = interrupt({"approval_id": approval_id})
        kind = "APPROVED" if answer.get("approved") else "TIMED_OUT" if answer.get("timeout") else "DENIED"
        who = "sentinel" if answer.get("timeout") else f"human:{answer.get('by', 'unknown')}"
        ctx.audit(iid, kind, who, {"summary": f"{step['action']} on {step['target']} via {answer.get('channel', '-')}",
                                   "approval_id": approval_id})
        return answer

    def execute(self, state: State) -> dict:
        ctx, iid, step = self.ctx, state["incident_id"], state["step"]
        action = ctx.registry.get(step["action"])
        refused = ctx.hard_reject(iid, step)      # complete mediation at the point of use
        pre = ctx.verifier.pre_action(step["target"], time.time())
        with ctx.edit(iid) as record:
            record["status"] = "EXECUTING"
        ctx.audit(iid, "ACTION_STARTED", payload={"summary": f"{step['action']} on {step['target']}",
                                                   "params": step["params"]})
        if refused:
            result = ActionResult(False, error=refused)
        else:
            ctx.budget.spend(iid, step["target"])
            try:
                result = action.apply(step["target"], step["params"])
            except Exception as exc:                # a broken tool is a failed attempt, never a crash
                result = ActionResult(False, error=f"{type(exc).__name__}: {exc}"[:500])
        ctx.audit(iid, "ACTION_FINISHED", payload={
            "summary": "ok" if result.ok else f"failed: {result.error}", **result.dict()})
        return {"result": result.dict(), "pre_action": [list(s) for s in pre]}

    def verify(self, state: State) -> dict:
        ctx, iid, step, result = self.ctx, state["incident_id"], state["step"], state["result"]
        with ctx.edit(iid) as record:
            record["status"] = "VERIFYING"
        if result["ok"]:
            fired = [(a["service"], a["signal"]) for a in record["alerts"]]
            report = ctx.verifier.run(step["target"], record["baseline"], state["pre_action"], fired)
        else:
            report = {"result": "FAIL", "reasons": [f"action did not run: {result['error']}"]}
        verdict = report["result"]
        with ctx.edit(iid) as record:
            record.setdefault("attempts_log", []).append(
                {"action": step["action"], "target": step["target"], "ts": time.time(), "result": verdict,
                 "reasons": report["reasons"], "report": report})
        ctx.audit(iid, f"VERIFY_{verdict}", payload={
            "summary": f"{step['action']}: p={report.get('p_value')} effect={report.get('effect_size')} "
                       f"{'; '.join(report['reasons'])}".strip(),
            **{k: report.get(k) for k in ("p_value", "effect_size", "reasons", "baseline", "post")}})
        return {"verdict": verdict}

    def undo(self, state: State) -> dict:
        ctx, iid, step, token = self.ctx, state["incident_id"], state["step"], state["result"].get("undo")
        if token is None:
            note = "no undo exists for this action"
        else:
            try:
                ctx.registry.get(step["action"]).undo(step["target"], token)
                note = "previous state restored"
            except Exception as exc:
                note = f"undo failed: {type(exc).__name__}: {exc}"[:300]
        ctx.audit(iid, "UNDO", payload={"summary": f"{step['action']}: {note}"})
        return {}

    def failed(self, state: State) -> dict:
        ctx, step = self.ctx, state["step"]
        ctx.store.record_outcome(state["symptom"], step["action"], False)
        attempts = state["attempts"] + 1
        return {"attempts": attempts, "tried": [*state["tried"], rung_key(step["action"], step["target"])],
                "decision": "quarantine" if attempts >= MAX_ATTEMPTS else "backoff"}

    def backoff(self, state: State) -> dict:
        wait = min(self.ctx.settings.backoff_s * 2 ** (state["attempts"] - 1), 300)
        with self.ctx.edit(state["incident_id"]) as record:
            record["status"] = "BACKOFF"
        self.ctx.sleep(wait)
        return {}

    def quarantine_check(self, state: State) -> dict:
        ctx, iid = self.ctx, state["incident_id"]
        with ctx.edit(iid) as record:
            record["status"] = "QUARANTINING"
        root = record["root"]
        if root == CLOUD_SERVICE:
            return {"decision": "escalate", "reason": "3 failed attempts; there is no cloud quarantine on the free tier"}
        step = {"action": "quarantine", "target": root, "params": {}, "source": "rules",
                "rationale": f"{state['attempts']} verified failures"}
        refused = ctx.hard_reject(iid, step)
        if refused:
            return {"decision": "escalate", "reason": f"cannot quarantine: {refused}"}
        if ctx.mode == "ReadOnly" or ctx.budget.breaker_open:
            return {"decision": "escalate", "reason": f"suggest only: quarantine of {root} is recommended"}
        why = ctx.quarantine_needs_approval(iid, root)
        if why:
            step["rationale"] += f"; approval needed because {why}"
        return {"step": step, "decision": "ask" if why else "isolate"}

    def quarantine_approval(self, state: State) -> dict:
        iid = state["incident_id"]
        answer = self._ask(iid, self.ctx.approval_id(iid, f"q{len(state['tried'])}"), state["step"])
        if answer.get("approved"):
            return {"decision": "isolate"}
        return {"decision": "escalate", "reason": "quarantine was not approved"}

    def quarantine(self, state: State) -> dict:
        ctx, iid, step = self.ctx, state["incident_id"], state["step"]
        try:
            result = ctx.registry.get("quarantine").apply(step["target"], {})
        except Exception as exc:
            result = ActionResult(False, error=f"{type(exc).__name__}: {exc}"[:500])
        if not result.ok:
            return {"decision": "escalate", "reason": f"quarantine failed: {result.error}"}
        ctx.mute(step["target"])
        self._close(iid, "QUARANTINED", "QUARANTINED",
                    f"{step['target']} isolated after {state['attempts']} failed attempts", result.dict())
        ctx.budget.outcome(False)
        self._breaker(iid)
        ctx.warn(iid)
        return {"decision": "done"}

    # endings
    def resolve(self, state: State) -> dict:
        ctx, iid, step = self.ctx, state["incident_id"], state["step"]
        ctx.store.record_outcome(state["symptom"], step["action"], True)
        ctx.budget.outcome(True)
        with ctx.edit(iid) as record:
            record.setdefault("timings", {})["resolved"] = time.time()
        self._close(iid, "RESOLVED", "RESOLVED", f"{step['action']} on {step['target']} passed verification")
        return {"tried": [*state["tried"], rung_key(step["action"], step["target"])]}

    def escalate(self, state: State) -> dict:
        ctx, iid = self.ctx, state["incident_id"]
        status = "ESCALATED_NO_RCA" if state.get("decision") == "no_rca" else "ESCALATED"
        self._close(iid, status, "ESCALATED", state.get("reason") or "needs a human")
        if state.get("attempts", 0):
            ctx.budget.outcome(False)
            self._breaker(iid)
        ctx.warn(iid)
        return {}

    def suggest(self, state: State) -> dict:
        step = state["step"]
        self.ctx.audit(state["incident_id"], "SUGGESTED", payload={
            "summary": f"would run {step['action']} on {step['target']}: {state['reason']}"})
        return {"reason": f"suggest only ({state['reason']})"}

    def postmortem(self, state: State) -> dict:
        ctx, iid = self.ctx, state["incident_id"]
        record = ctx.record(iid)
        report = reporter.run(ctx.llm, record, ctx.store.events(iid))
        with ctx.edit(iid) as record:
            record["postmortem"] = report["markdown"]
        ctx.audit(iid, "POSTMORTEM", actor(report["source"]), {"summary": "postmortem written"})
        outcomes = "; ".join(f"{a['action']} {a['result']}" for a in record.get("attempts_log", []))
        similar.add(ctx.store, ctx.llm, f"{iid}-{record.get('reopened', 0)}", "incident",
                    f"{record.get('symptom')} on {record.get('root')}",
                    f"{similar.signature(record)}. Outcome {record['status']}. {outcomes}", "observed")
        ctx.finish(iid, resolved=record["status"] == "RESOLVED")
        return {}

    def _close(self, iid, status, event, summary, extra=None):
        with self.ctx.edit(iid) as record:
            record["status"] = status
            record.setdefault("timings", {})["ended"] = time.time()
        self.ctx.audit(iid, event, payload={"summary": summary, **(extra or {})})

    def _breaker(self, iid):
        if self.ctx.budget.breaker_open:
            self.ctx.audit(iid, "CIRCUIT_OPEN", payload={"summary": "3 incidents in a row failed: suggest only"})


def build(ctx, checkpointer):
    nodes = Nodes(ctx)
    graph = StateGraph(State)
    for name in ("triage", "close_noise", "investigate", "plan", "risk", "approval", "execute", "verify", "undo",
                 "failed", "backoff", "quarantine_check", "quarantine_approval", "quarantine", "resolve",
                 "escalate", "suggest", "postmortem"):
        graph.add_node(name, getattr(nodes, name))

    def on(source: str, key: str, table: dict):
        graph.add_conditional_edges(source, lambda s: table[s[key]], list(set(table.values())))

    graph.add_edge(START, "triage")
    graph.add_conditional_edges("triage", lambda s: "close_noise" if s["noise"] else "investigate",
                                ["close_noise", "investigate"])
    graph.add_edge("close_noise", END)
    on("investigate", "decision", {"plan": "plan", "no_rca": "escalate"})
    on("plan", "decision", {"risk": "risk", "exhausted": "escalate"})
    on("risk", "decision", {"reject": "plan", "approval": "approval", "execute": "execute", "suggest": "suggest"})
    on("approval", "decision", {"execute": "execute", "skip": "plan"})
    graph.add_edge("execute", "verify")
    on("verify", "verdict", {"PASS": "resolve", "FAIL": "failed", "WORSE": "undo"})
    graph.add_edge("undo", "failed")
    on("failed", "decision", {"quarantine": "quarantine_check", "backoff": "backoff"})
    graph.add_edge("backoff", "plan")
    on("quarantine_check", "decision",
       {"escalate": "escalate", "ask": "quarantine_approval", "isolate": "quarantine"})
    on("quarantine_approval", "decision", {"isolate": "quarantine", "escalate": "escalate"})
    on("quarantine", "decision", {"done": "postmortem", "escalate": "escalate"})
    graph.add_edge("suggest", "escalate")
    graph.add_edge("resolve", "postmortem")
    graph.add_edge("escalate", "postmortem")
    graph.add_edge("postmortem", END)
    return graph.compile(checkpointer=checkpointer)

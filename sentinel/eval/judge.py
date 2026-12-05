"""Cross-family LLM judge, used by the evaluation only. Scores sit beside the code metrics."""
import json

from ..agents import prompt
from ..agents.schemas import JudgeScore


def judge(router, record: dict, truth: dict) -> dict | None:
    case = {"ground_truth": truth, "rca": record.get("rca"),
            "plan": [{"action": a.get("action"), "target": a.get("target")} for a in record.get("attempts_log", [])]}
    reply, model = router.structured("judge", prompt("judge"), json.dumps(case)[:12000], JudgeScore, record["id"])
    return {**reply.model_dump(), "model": model} if reply else None

"""Success estimates per action, and the preference-pair export for a future DPO run."""
from ..agents.planner import posterior


def table(rows: list[dict]) -> list[dict]:
    return [{**r, "estimate": round(posterior([r], r["action"]), 2)} for r in rows]


def preference_pairs(incidents: list[dict]) -> list[dict]:
    """{prompt, chosen, rejected} from human denials and verification outcomes."""
    pairs = []
    for record in incidents:
        log = record.get("attempts_log", [])
        good = [a for a in log if a["result"] == "PASS"]
        bad = [a for a in log if a["result"] in ("FAIL", "WORSE", "DENIED")]
        prompt = f"Symptom {record.get('symptom')} on {record.get('root')}. Services: {', '.join(record['services'])}."
        pairs += [{"prompt": prompt, "chosen": f"{g['action']} {g['target']}",
                   "rejected": f"{b['action']} {b['target']}"} for g in good for b in bad]
    return pairs

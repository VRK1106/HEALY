"""Root cause: the ranker orders candidates, a model explains them, code checks the citations."""
import json
from collections import Counter

from . import prompt
from .schemas import RCA

VOTES = 3
LOW_AGREEMENT_CONFIDENCE = 0.5


def rules_rca(pack: dict, facts: dict, symptom: str, decisive: bool) -> dict:
    hypotheses = []
    for index, candidate in enumerate(pack["candidates"]):
        service = candidate["component"]
        mine = [a for a in facts["alerts"] if a["service"] == service]
        claims = [{"text": facts["evidence"][a["evidence_id"]]["text"], "evidence_ids": [a["evidence_id"]]}
                  for a in sorted(mine, key=lambda a: -abs(a["z"]))[:3] if a["evidence_id"] in facts["evidence"]]
        if not claims:
            continue
        confidence = (0.85 if decisive else 0.55) if index == 0 else round(candidate["share"] * 0.6, 2)
        hypotheses.append({"component": service, "fault_type": symptom, "confidence": confidence, "claims": claims})
    return {"hypotheses": hypotheses[:3]}


def run(router, pack: dict, facts: dict, symptom: str, decisive: bool, incident: str) -> dict:
    allowed = {c["component"] for c in pack["candidates"]} | set(pack.get("services", []))
    reply, model = router.structured("investigator", prompt("investigator"), json.dumps(pack), RCA, incident)
    if reply:
        data = reply.model_dump()
        data["hypotheses"] = [h for h in data["hypotheses"] if h["component"] in allowed]
        if data["hypotheses"]:
            data["source"] = model
            data["consistency"] = self_consistency(router, pack, data["hypotheses"][0], incident)
            if data["consistency"].get("level") == "low":
                top = data["hypotheses"][0]
                top["confidence"] = min(top["confidence"], LOW_AGREEMENT_CONFIDENCE)
            return data
    return {**rules_rca(pack, facts, symptom, decisive), "source": "rules", "consistency": {"level": "n/a"}}


def self_consistency(router, pack: dict, top: dict, incident: str, k: int = VOTES) -> dict:
    """k independent samples; agreement on (component, fault type) is the confidence signal."""
    votes = []
    for _ in range(k):
        reply, _model = router.structured("vote", prompt("investigator"), json.dumps(pack), RCA, incident, 0.7)
        if reply:
            first = reply.hypotheses[0]
            votes.append((first.component, first.fault_type))
    if not votes:
        return {"level": "n/a", "votes": 0}
    agree = Counter(votes)[(top["component"], top["fault_type"])]
    level = "high" if agree == k else "medium" if agree * 2 > k else "low"
    return {"level": level, "agree": agree, "votes": len(votes), "k": k}

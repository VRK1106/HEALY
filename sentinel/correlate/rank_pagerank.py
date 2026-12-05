"""BARO-like robust scoring, personalized PageRank towards dependencies, earliest-onset bonus."""
import networkx as nx

from ..models import Anomaly
from .graph import Dependencies

Z_CAP = 50.0
ONSET_BONUS = 0.10
EPS = 0.01
# a forecast or a log line is weaker proof of cause than a broken metric on the service itself
WEIGHT = {"down": 1.0, "restarts": 1.0, "log_new_template": 0.8}


def service_scores(anomalies: list[Anomaly]) -> dict[str, float]:
    scores: dict[str, float] = {}
    for a in anomalies:
        z = min(abs(a.z), Z_CAP) * WEIGHT.get(a.signal, 1.0)
        scores[a.service] = max(scores.get(a.service, 0.0), z)
    return scores


def rank(anomalies: list[Anomaly], deps: Dependencies, top: int = 3) -> list[dict]:
    scores = service_scores(anomalies)
    if not scores:
        return []
    peak = max(scores.values()) or 1.0
    own = {s: v / peak for s, v in scores.items()}
    walk = nx.DiGraph()
    walk.add_nodes_from(deps.g.nodes)
    for caller, dependency in deps.g.edges:
        walk.add_edge(caller, dependency, weight=own.get(dependency, 0) + EPS)
    for node in walk.nodes:
        # a self-loop lets blame stay on a sick service whose own dependencies look healthy
        walk.add_edge(node, node, weight=own.get(node, 0) + EPS)
    ppr = nx.pagerank(walk, alpha=0.85, weight="weight",
                      personalization={n: own.get(n, 0) for n in walk.nodes})
    first = min(a.onset for a in anomalies)
    onsets = {s: min(a.onset for a in anomalies if a.service == s) for s in scores}
    ranked = []
    for service, own_score in own.items():
        bonus = ONSET_BONUS if onsets[service] - first < 1 else 0.0
        ranked.append({"component": service, "score": ppr.get(service, 0) * (0.5 + own_score) + bonus * own_score,
                       "z": round(scores[service], 1), "onset": onsets[service]})
    ranked.sort(key=lambda r: (-r["score"], r["onset"]))
    ranked = ranked[:top]
    total = sum(r["score"] for r in ranked) or 1.0
    for r in ranked:
        r["share"] = round(r["score"] / total, 3)
        r["score"] = round(r["score"], 4)
    return ranked

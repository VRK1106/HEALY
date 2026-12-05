"""The evidence pack: small (about 2.5K tokens), redacted, with log text fenced as untrusted."""
import json

from ..safety.injection import fence
from ..safety.redact import Redactor

MAX_CHARS = 9000
MAX_DELTAS, MAX_TEMPLATES = 6, 5


def build(record: dict, ranked: list[dict], deps, templates: list[dict], similar: list[dict],
          redactor: Redactor) -> dict:
    alerts = sorted(record["alerts"], key=lambda a: -abs(a["z"]))
    metric = [record["evidence"][a["evidence_id"]] for a in alerts
              if a["evidence_id"] in record["evidence"] and not a["signal"].startswith("log_")]
    other = [e for e in record["evidence"].values() if e["kind"] in ("log", "deploy")]
    top = ranked[0]["component"] if ranked else ""
    pack = {
        "incident": record["id"], "severity": record["severity"], "services": record["services"],
        "candidates": [{**{k: r[k] for k in ("component", "share", "z")},
                        "onset_s": round(r["onset"] - record["onset"], 1)} for r in ranked],
        "metric_evidence": [{"id": e["id"], "text": e["text"]} for e in metric[:MAX_DELTAS]],
        "log_evidence": [{"id": e["id"], "text": fence(e["text"]) if e["kind"] == "log" else e["text"]}
                         for e in other[-MAX_TEMPLATES:]],
        "templates": [{"count": t["count"], "sample": fence(t["sample"])} for t in templates[:MAX_TEMPLATES]],
        "neighbourhood": deps.neighbourhood(top) if top else {},
        "similar_past_incidents": [s["text"][:320] for s in similar[:3]],
    }
    pack = redactor.deep(pack)
    for key in ("similar_past_incidents", "templates", "log_evidence", "metric_evidence"):
        while len(json.dumps(pack)) > MAX_CHARS and len(pack[key]) > 1:
            pack[key].pop()
    return pack

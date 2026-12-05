"""Postmortem: the timeline comes from the audit log, a model only writes the prose."""
import json
import time

from . import prompt
from .schemas import Postmortem


def timeline(events: list[dict]) -> list[str]:
    lines = []
    for e in events:
        data = json.loads(e["payload_json"])
        note = data.get("summary") or ""
        lines.append(f"{time.strftime('%H:%M:%S', time.gmtime(e['ts']))} UTC  {e['type']}  ({e['actor']}) {note}".rstrip())
    return lines


def run(router, record: dict, events: list[dict]) -> dict:
    top = (record.get("rca") or {}).get("hypotheses") or [{}]
    facts = {"outcome": record["status"], "symptom": record.get("symptom"), "root": top[0].get("component"),
             "services": record["services"],
             "attempts": [{k: a.get(k) for k in ("action", "target", "result", "reasons")}
                          for a in record.get("attempts_log", [])]}
    reply, model = router.structured("reporter", prompt("reporter"), json.dumps(facts), Postmortem, record["id"])
    if reply:
        prose, source = reply.model_dump(), model
    else:
        tried = ", ".join(f"{a['action']} on {a['target']} ({a['result']})" for a in facts["attempts"]) or "nothing"
        failed = [a for a in facts["attempts"] if a["result"] != "PASS"]
        prose = {"summary": f"{facts['symptom']} traced to {facts['root']}. Outcome: {facts['outcome']}.",
                 "impact": f"Affected services: {', '.join(record['services'])}.",
                 "what_worked": f"Actions run: {tried}.",
                 "what_sentinel_got_wrong": (f"{len(failed)} action(s) did not restore the baseline."
                                             if failed else "No failed action was recorded."),
                 "follow_ups": ["Confirm the underlying fault is removed, not only masked."]}
        source = "rules"
    body = [f"# Incident {record['id']}: {record['status']}", "", prose["summary"], "",
            f"**Impact.** {prose['impact']}", "", f"**What worked.** {prose['what_worked']}", "",
            f"**What Sentinel got wrong.** {prose['what_sentinel_got_wrong']}", "", "## Follow-ups",
            *[f"- {item}" for item in prose["follow_ups"]], "", "## Timeline (from the audit log)", "```",
            *timeline(events), "```", "", f"Prose written by: {source}"]
    return {"markdown": "\n".join(body), "source": source}

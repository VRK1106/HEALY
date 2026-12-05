"""Adaption Adaptive Data: invent the synthetic incident corpus and runbooks, then fetch them.

    python -m sentinel.eval.adaption_data estimate     price both jobs, generate nothing
    python -m sentinel.eval.adaption_data launch       start them
    python -m sentinel.eval.adaption_data fetch        download finished rows to data/adaption/

Check and edit the rows before using them. They are synthetic and must be presented as such.
Needs ADAPTION_API_KEY. This script has not been run against the live service by its author.
"""
import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / "data" / "adaption"
JOBS = {
    "sentinel-incidents": (300, "Labelled synthetic production incidents for a Docker Compose web shop (gateway, "
                                "orders, inventory, postgres, redis). Each completion is one JSON object with keys "
                                "symptom_class (one of resource_exhaustion_cpu, memory_leak, db_connection_exhaustion, "
                                "crash_loop, bad_deploy, bad_config, cloud_canary_latency), service, log_lines, "
                                "metric_deltas, root_cause, correct_action."),
    "sentinel-runbooks": (50, "Short operations runbooks for the same web shop: symptom, how to confirm it, safe "
                              "first action, risky actions that need human approval, and how to verify recovery."),
}


def main(argv=None) -> int:
    verb = (argv or sys.argv[1:] or ["estimate"])[0]
    from adaption import Adaption
    client = Adaption()
    OUT.mkdir(parents=True, exist_ok=True)
    ids = OUT / "jobs.json"
    if verb in ("estimate", "launch"):
        started = {}
        for name, (rows, description) in JOBS.items():
            reply = client.datasets.invent(name=name, rows=rows, dataset_prompt=description,
                                           estimate=verb == "estimate")
            print(name, reply.model_dump())
            started[name] = reply.id
        if verb == "launch":
            ids.write_text(json.dumps(started), encoding="utf-8")
    elif verb == "fetch":
        for name, dataset_id in json.loads(ids.read_text(encoding="utf-8")).items():
            status = client.datasets.wait_for_completion(dataset_id)
            print(name, status.status, status.row_count)
            client.datasets.download(dataset_id, file_format="jsonl").write_to_file(OUT / f"{name}.jsonl")
    else:
        raise SystemExit(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main())

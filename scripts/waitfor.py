"""Wait until a given time passes or an incident reaches a final state."""
import sys
import time

import httpx

FINAL = ("RESOLVED", "ESCALATED", "ESCALATED_NO_RCA", "QUARANTINED", "CLOSED_NOISE", "AWAITING_APPROVAL")
since, limit = float(sys.argv[1]), float(sys.argv[2])
end = time.time() + limit
while time.time() < end:
    found = [i for i in httpx.get("http://127.0.0.1:8080/api/incidents").json()["incidents"] if i["opened"] > since]
    if found and all(i["status"] in FINAL and (i["status"] == "AWAITING_APPROVAL" or i.get("postmortem")) for i in found):
        break
    time.sleep(5)

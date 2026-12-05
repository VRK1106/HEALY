"""Print a one-screen view of the agent and its incidents."""
import httpx, sys, json, time
C="http://127.0.0.1:8080"
h=httpx.get(C+"/api/health").json()
print("online",h["online"],"mode",h["snapshot"].get("mode"),h["snapshot"].get("budget"))
for n,s in (h["snapshot"].get("services") or {}).items():
    last={k:[round(x,3) for x in v[-6:]] for k,v in s["series"].items()}
    print(n,s["state"],f'{s["healthy"]}/{s["replicas"]}',last)
for i in httpx.get(C+"/api/incidents").json()["incidents"][:6]:
    print(i["id"],i["status"],i["severity"],i.get("root"),i.get("symptom"),i["raw_alerts"],[(a["action"],a["result"]) for a in i.get("attempts_log",[])])

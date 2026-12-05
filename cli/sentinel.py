"""Small CLI over the control plane's API: sentinel incidents | approve <id> | release <svc> | mode <mode>."""
import argparse
import sys

import httpx

from scripts.tasks import CONTROL, command

MODES = {"readonly": "ReadOnly", "review": "Review", "autonomous": "Autonomous"}


def get(path: str) -> dict:
    return httpx.get(f"{CONTROL}{path}", timeout=15).raise_for_status().json()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="sentinel")
    sub = parser.add_subparsers(dest="verb", required=True)
    for verb in ("incidents", "health", "approvals", "verify", "reset"):
        sub.add_parser(verb)
    for verb, arg in (("incident", "id"), ("approve", "id"), ("deny", "id"), ("release", "component"), ("mode", "mode")):
        sub.add_parser(verb).add_argument(arg)
    args = parser.parse_args(argv)
    if args.verb == "incidents":
        for i in get("/api/incidents")["incidents"]:
            print(f"{i['id']}  {i['status']:<16} {i['severity']:<8} root={i.get('root')}  alerts={i['raw_alerts']}")
    elif args.verb == "incident":
        for e in get(f"/api/incidents/{args.id}")["events"]:
            print(f"{e['type']:<20} {e['actor']:<16} {e['payload_json'][:140]}")
    elif args.verb == "health":
        data = get("/api/health")
        print(f"agent online={data['online']} age={data['age_s']}s mode={data['snapshot'].get('mode')}")
        for name, svc in (data["snapshot"].get("services") or {}).items():
            print(f"  {name:<14} {svc['state']:<12} {svc['healthy']}/{svc['replicas']}")
    elif args.verb == "approvals":
        for a in get("/api/approvals")["approvals"]:
            print(f"{a['id']}  {a['status']:<10} {a['data']['action']} on {a['data']['target']}")
    elif args.verb == "verify":
        result = get("/api/verify-chain")
        print(result["detail"])
        return 0 if result["ok"] else 1
    else:
        data = {"approve": lambda: {"approval_id": args.id}, "deny": lambda: {"approval_id": args.id},
                "release": lambda: {"component": args.component},
                "mode": lambda: {"mode": MODES.get(args.mode.lower(), args.mode)}, "reset": dict}[args.verb]()
        ok = command(args.verb, data)
        print("done" if ok else "refused (already decided, expired or invalid)")
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

# Sentinel

A small closed-loop self-healing agent for a Docker Compose application. It detects a fault, works out which service
is the likely cause, proposes a fix, checks the risk, asks a human when the fix is risky, applies it, **verifies it
statistically**, tries a different fix if that fails, and isolates the service after three failures. Every step goes
into a hash-chained audit log.

```
 demo app (gateway -> orders -> inventory -> postgres, redis)
      |  stats, metrics, logs                         ^  typed actions only
      v                                               |
 detect -> correlate -> triage -> investigate -> plan -> RISK GUARD -> approve? -> execute
                                                  ^                                  |
                                                  |        FAIL / WORSE (undo)       v
                                                  +---- next rung, max 3 ------- VERIFY -- PASS --> resolved
                                                              |
                                                              +--> quarantine + warn a human
      |
      v  outbound only
 control plane (dashboard, approvals, audit mirror, agent watchdog)  +  cloud canary
```

## Status

| Area | State |
|---|---|
| Local loop on Docker Compose | Working; measured results in [docs/eval_report.md](docs/eval_report.md) |
| Cloud deployment (Render, Supabase) | **Not deployed.** Blueprint and steps ready; local stand-ins run the same code |
| Telegram, Groq, Adaption, OpenRouter, NIM, Render API | **Tested only against fakes**; no keys were available |
| Models actually used | Local Qwen3.5 4B (triage, reports) and nomic-embed-text; root cause and planning run on rules |
| Backup video | Not recorded; script in [docs/DEMO.md](docs/DEMO.md) |

## Quick start

Needs Docker Desktop and Python 3.12. Everything else is optional.

```powershell
py -3.12 -m venv .venv
```

```powershell
.venv\Scripts\python -m pip install -r requirements.txt
```

```powershell
.venv\Scripts\python -m scripts.tasks up
```

Wait 150 seconds for a baseline, then inject a CPU fault:

```powershell
.venv\Scripts\python -m scripts.tasks demo-s1
```

Watch it at <http://127.0.0.1:8080> (sign in with `local-demo-token` to approve actions).

To add keys, copy `.env.example` to `.env`. All values are optional.

## Model roles

| Role | Preferred model | Without keys |
|---|---|---|
| Triage | local Qwen3.5 4B | same (or rules without Ollama) |
| Root cause | Adaption `sentinel-ops` stack, then Groq gpt-oss-120b | rules over the statistical ranking |
| Planner | Groq gpt-oss-120b | escalation ladder, ordered by past success |
| Risk, execution, verification | **no model, by design** | same |
| Report | Adaption or local 4B | local 4B or template |
| Judge (evaluation) | Adaption GLM-5.2 | not run |

Details: [docs/AI.md](docs/AI.md).

## Documentation

- [Architecture](docs/ARCHITECTURE.md): diagrams, state machine, risk policy, action catalog, failure modes
- [AI implementation](docs/AI.md)
- [Cloud setup](docs/CLOUD.md)
- [Demo walkthrough](docs/DEMO.md)
- [Evaluation report](docs/eval_report.md)
- [Disclosures and prior art](docs/DISCLOSURES.md)

## Safety

Sentinel touches only containers labelled with its demo Compose project, refuses to act on its own containers, has no
delete or database-failover action, rejects empty targets, limits how often it acts, and needs approval for risky
steps. It reaches Docker through a socket proxy limited to containers, networks and image reads, with `exec`, volumes
and builds off. **This is still powerful access** (a proxy that can create containers is close to host access); run it
only on a machine and application you own.

## Differences from the project plan

- A `bad_config` symptom class and ladder were added (needed for the fault no action fixes).
- The `crash_loop` ladder has two rungs, so it escalates before reaching three failures.
- Services use a small latency-aware client-side load balancer, so adding a replica actually relieves a hot one.
- `orders` and `inventory` use separate database roles, so connection exhaustion stays attributable.
- The socket proxy also allows image reads, which `docker compose` needs.
- Quarantine does not count against the action budget.
- The cloud canary uses a 1500 ms latency floor; local services use 300 ms.
- Verification allows p95 up to 1.2x the baseline **or** baseline + 50 ms, whichever is larger. With a 70 ms
  baseline the plain 1.2x rule failed services that had recovered.
- The local model may only overrule undecided rules with `bad_config` or `resource_exhaustion_cpu`.
- Knowledge-base vectors are stored in the agent's SQLite file, not in pgvector.
- Not built: MCP server, two-person approval, AutoScientist, Vercel.

## Limitations

- One laptop, one demo application with injected faults. Not tested on real production traffic.
- Faults, detector thresholds, rules and test scenarios share one author, so results are optimistic.
- Verification soaks for 60 s; slow-returning faults can pass and then reopen.
- A fault already present while the detectors warm up (the first minute after start or reset) is learned as normal
  and not reported. Start from a healthy application.
- The database is initialised only on an empty volume. After changing `deploy/postgres-init.sql`, run
  `docker compose up -d --force-recreate --renew-anon-volumes postgres`.
- Regex redaction and injection heuristics are partial defences.
- The dashboard is readable by anyone who can reach it; only writes need the token.
- The dashboard loads htmx from a public CDN.
- No manual MTTR baseline has been measured.

## Development

```powershell
.venv\Scripts\python -m pytest -q
```

Code layout: `sentinel/` agent, `control_plane/` dashboard, `demo_app/` and `loadgen/` the target, `cli/`, `scripts/`,
`tests/`.

# Architecture

Sentinel is a closed loop: detect, correlate, diagnose, plan, check risk, ask a human when needed, act, verify, and
either resolve, try something else, or isolate the failing component.

One rule shapes the design: **models propose, deterministic code decides and acts.** No model has a mutating tool.

## System diagram

```
                 +---------------------- CLOUD (free PaaS) ------------------------+
  Operator       |  Render web service: sentinel-control (FastAPI + Jinja/HTMX)    |
  phone/laptop   |    /            dashboard pages                                 |
  browser  ----->|    /api/*       incidents, events, approvals, commands, health  |
                 |    watchdog     no agent heartbeat for 60s -> Telegram alert    |
                 |        | SQL (pooled)                                           |
                 |  Supabase Postgres: mirror of incidents, events (hash chain),   |
                 |                     approvals, commands, evals                  |
                 |                                                                 |
                 |  Render web service: cloud-canary (FastAPI, /chaos/latency)     |
                 +--------^-------------------------------^------------------------+
                          | HTTPS outbound only:          | HTTPS: synthetic probe +
                          | POST events, GET commands     | Render API restart/rollback
                          | (every 2 s)                   |
 +------------------------+------- LAPTOP: Docker Compose (authorized env) -------+
 |  sentinel-core (one Python process, LangGraph, SqliteSaver checkpointer)       |
 |   Collector -> Detector -> Correlator -> [Agents graph] -> Risk Guard          |
 |        -> Executor -> Verifier -> Audit/Sync        Telegram long-poll bot     |
 |     |  Docker API via docker-socket-proxy                                      |
 |     |  Ollama: qwen3.5:4b (triage), nomic-embed-text (KB)  [host GPU]          |
 |  sentinel-demo app (project label):                                            |
 |    loadgen -> gateway -> orders -> inventory -> postgres                       |
 |                        \-> redis (cache, flags)   networks: app_net,           |
 |    app services: /metrics, /healthz, /chaos/*     quarantine_net               |
 +--------------------------------------------------------------------------------+
            hosted open-weight LLMs, optional (redacted evidence only):
            Adaption stack:sentinel-ops | Groq gpt-oss-120b |
            OpenRouter / NVIDIA NIM fallback | Groq llama-prompt-guard-2
```

Until cloud keys are added, `control` and `canary` containers on the laptop stand in for the two Render services
(see [CLOUD.md](CLOUD.md)). They run the same code.

## The loop

```
 loadgen traffic
       |
 [WATCHER] stats + /metrics + logs (Drain3) + canary probe        every 5 s (canary 15 s)
       | anomalies (robust z, floors, persistence, memory forecast)
 [CORRELATOR] fingerprint, +-3 min window, graph adjacency, severity
       | one incident
       v
   [TRIAGE] --noise--> [CLOSED_NOISE]
       |
   [INVESTIGATING] ranked candidates + redacted evidence -> RCA --no cause--> [ESCALATED_NO_RCA]
       |
   [PLANNING] <------------------------------------------------------------------+
       | next untried rung of the ladder        (ladder exhausted -> ESCALATED)  |
   [RISK_CHECK] --REJECT--> back to PLANNING                                     |
       |    \                                                                    |
       |     RISKY --> [AWAITING_APPROVAL] --deny / timeout--> skip rung --------+
       |                      | approve                                          |
       v SAFE                 v                                                  |
   [EXECUTING] ---------> [VERIFYING]                                            |
                           |   |    \                                            |
                      PASS |   |FAIL \ WORSE -> undo                             |
                           v   +------+                                          |
                     [RESOLVED]       v                                          |
                           |     attempts += 1                                   |
                           |     attempts < 3 ? --yes--> [BACKOFF 10s*2^k] ------+
                           |          | no
                           |          v
                           |     [QUARANTINING] stateful target -> approval needed
                           |          v
                           |     [QUARANTINED] -> Telegram WARNING (human required)
                           v          v
                         [POSTMORTEM] + knowledge base entry
```

One LangGraph thread per incident (`thread_id` = incident id), checkpointed to SQLite, so a pending approval survives a
restart of `sentinel-core`. The approval node sends the request idempotently and then calls `interrupt()`; execution is
a separate node, because a resumed node starts again from its first line.

Rules of the loop:

- Only an action that **ran and failed verification** counts as an attempt. A denied or timed-out rung is skipped.
- If the ladder runs out before three failures, the incident escalates without quarantine.
- If the same component alerts again within 10 minutes of being resolved, the same incident reopens and continues up
  the ladder.

## Components

| Part | Code | Job |
|---|---|---|
| Watcher | `sentinel/collect`, `sentinel/detect` | Docker stats, `/metrics` scrape, log tail into Drain3 (four log signals), canary probe. A metric is anomalous when robust z > 3.5 on 3 samples in a row **and** an absolute floor is crossed (p95 300 ms, error rate 2%, CPU 85%, memory 85%). Theil-Sen slope forecasts memory exhaustion. |
| Correlator | `sentinel/correlate` | Fingerprints and dedupes alerts, groups related services within ±3 minutes, ranks root-cause candidates (BARO-like robust score, personalized PageRank over the dependency graph, earliest-onset bonus), builds a size-capped evidence pack. |
| Agents | `sentinel/agents`, `sentinel/llm` | Triage, Investigator, Planner, Reporter. Each returns schema-validated JSON and has a rules fallback. See [AI.md](AI.md). |
| Risk Guard | `sentinel/safety/risk_guard.py` | Deterministic SAFE / RISKY / REJECT. |
| Executor | `sentinel/actions` | Typed actions with `plan()` (dry run), `apply()` and, where possible, `undo()`. |
| Verifier | `sentinel/verify` | Health wait, synthetic requests, soak window, Mann-Whitney U against the pre-incident baseline. |
| Audit and sync | `sentinel/audit` | Append-only hash-chained events; ordered push to the control plane; command poll. |
| Control plane | `control_plane` | Dashboard, API, approval and command queue, agent watchdog. |
| Notifier | `sentinel/notify` | Telegram long polling, user-id allowlist. |

Severity decides whether anything happens. A lone resource or log signal is `info` and never opens an incident.
Latency, or high memory that is still climbing, is `warning`. A dead or restarting container, or errors plus another
signal, is `critical`.

## Risk policy

Checks run in this order.

**1. Hard rejects:** action not in the registry; empty target; target that is not exactly one service; target not in
the live inventory of labelled containers; Sentinel's own containers; action that does not apply to the target;
parameters out of bounds. The same check runs again at the moment of execution.

**2. Score:** the action's base score plus:

| Modifier | Points |
|---|---|
| Stateful target (`postgres`) | +3 |
| Not reversible | +3 |
| Data-loss risk | +3 |
| Per directly dependent service (blast radius) | +1, at most 3 |
| User-facing service (`gateway`, `cloud-canary`) | +1 |
| Incurs cost | +2 |
| Diagnosis confidence below 0.7 | +2 |
| Prompt-injection flag in the evidence | +3 |
| Global action budget over 80% used | +2 |

**Score 3 or more is RISKY** and needs approval. Run mode `Review` makes every action RISKY. `ReadOnly` only suggests.

**3. Limits:** at most 5 actions in 10 minutes, 3 per component per incident. After 3 failed incidents in a row the
circuit breaker opens and Sentinel only suggests.

**4. Quarantine** after three verified failures runs without approval, except on a stateful target, where it asks.

## Action catalog

| Action | What it does | Base | Undo |
|---|---|---|---|
| `collect_diagnostics` | log tail and stats | 0 | not needed |
| `restart_container` | restart with a 10 s grace period | 1 | not needed |
| `scale_out` | `docker compose up --scale`, at most 3 replicas, `orders` and `inventory` | 1 | scale back |
| `raise_resource_limits` | 1.5x memory and CPU, up to a ceiling | 1 | restore |
| `flip_feature_flag` | Redis flag | 1 | flip back |
| `clear_cache` | flush the cache | 2 | none |
| `kill_idle_connections` | cancel, then terminate, idle sessions of the app role | 3 | none |
| `shed_load` | gateway load-shedding flag | 3 | flag off |
| `rollback_deployment` | redeploy the previous image tag | 3 | roll forward |
| `render_restart` | restart the cloud canary through the Render API | 1 | not needed |
| `render_rollback` | roll the canary back to the last good deploy | 3 | none |
| `quarantine` | move the container from `app_net` to `quarantine_net` | 3 | `release` |

There is no delete, volume prune or database failover action. Anything not in this table is rejected.

## Escalation ladders

| Symptom class | Rung 1 | Rung 2 | Rung 3 |
|---|---|---|---|
| `resource_exhaustion_cpu` | scale_out | restart_container | raise_resource_limits |
| `memory_leak` | restart_container | raise_resource_limits | rollback_deployment |
| `db_connection_exhaustion` | restart_container (caller) | kill_idle_connections | shed_load (gateway) |
| `crash_loop` | restart_container | rollback_deployment | — |
| `bad_deploy` | rollback_deployment | flip_feature_flag | restart_container |
| `bad_config` | restart_container | scale_out | raise_resource_limits |
| `cloud_canary_latency` | render_restart | render_rollback | — |

After three failed attempts the root component is quarantined (the cloud canary is escalated instead, since the free
tier has no quarantine). The Planner may reorder rungs by past success, `(s+1)/(s+f+2)`; it cannot add actions, and
the risk policy applies whatever the order.

## Verification

1. Wait up to 30 s for the container health check.
2. Send 30 synthetic requests through the gateway.
3. Collect a 60 s soak window.
4. **PASS** needs: error rate under 1%; no significant latency shift against the baseline stored before the incident
   (fail when Mann-Whitney p < 0.01 *and* median above 1.2x); p95 under the larger of 1.2x baseline p95 and
   baseline p95 + 50 ms; fired CPU and memory signals
   back under their floors. With fewer than 20 baseline samples an absolute p95 limit is used and the report says so.
5. **WORSE** compares against the window just before the action; it runs `undo()` before counting the failure.

A 60 s soak is a demo setting. Production would use a longer window.

## Failure modes

| Failure | What happens |
|---|---|
| No model, or every model fails | Rules do triage, RCA and planning. Detection, risk and verification never needed a model. |
| Model returns invalid JSON | One repair retry, then the next model, then rules. |
| Model proposes an unknown or destructive action | Rejected and recorded in the audit log. |
| Log lines carry instructions | Fenced as untrusted data, flagged, risk score +3. The registry limits what can happen at all. |
| Action raises or fails | Counts as a failed attempt; the loop continues. |
| Nobody answers an approval | Times out after 300 s; the rung is skipped. |
| Two people answer | The first answer wins. |
| `sentinel-core` restarts | Graph state and approvals are on disk; open incidents resume. |
| Control plane unreachable | Events queue locally and are pushed in order later. Telegram still works. |
| Laptop or agent dies | The cloud watchdog alerts after 60 s of silence (needs the Render deployment). |
| Cloud canary cold start | A slow first probe followed by fast ones is logged as `COLD_START`; no action. |
| Sentinel cannot fix it | Quarantine or escalation with a warning. It never keeps retrying. |

The laptop is a single point of failure. The watchdog reports that; it does not remove it.

## Scaling beyond the demo

The action registry is the adapter boundary: Kubernetes or another cloud API would plug in as new action classes behind
the same Risk Guard. The control plane is stateless over Postgres. None of this has been tested beyond one laptop.

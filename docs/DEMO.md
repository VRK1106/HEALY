# Demo walkthrough

## Requirements

- Docker Desktop (tested with Docker 29.1.3 on Windows 11)
- Python 3.12 on the host for the task runner, CLI, tests and evaluation
- Optional: [Ollama](https://ollama.com) with `qwen3.5:4b` and `nomic-embed-text`. Without it, Sentinel runs on rules.
- Free ports 8000, 8080 and 8090 on 127.0.0.1

## Set up

```powershell
py -3.12 -m venv .venv
```

```powershell
.venv\Scripts\python -m pip install -r requirements.txt
```

```powershell
.venv\Scripts\python -m scripts.tasks up
```

Optional local models:

```powershell
ollama pull qwen3.5:4b
```

```powershell
ollama pull nomic-embed-text
```

Where `make` exists, `make PY=.venv/Scripts/python demo-s1` is the same as
`.venv\Scripts\python -m scripts.tasks demo-s1`. On Linux or macOS use `.venv/bin/python`.

Dashboard: <http://127.0.0.1:8080>. Sign in with the control token (default `local-demo-token`, for local use only).

## Rules-only mode (no models, no keys)

With no keys and no Ollama, this is what you get automatically. To force it even with models present, put
`LLM_MODE=rules` in `.env` and run `docker compose up -d --force-recreate sentinel-core`.

## Before each scenario

```powershell
.venv\Scripts\python -m scripts.tasks reset
```

Then **wait 150 seconds** (270 for S6). Detectors need quiet samples and verification needs a baseline. Injecting
earlier gives weaker or no detection.

## Scenarios

Inject with `.venv\Scripts\python -m scripts.tasks demo-<name>` and follow the incident on the dashboard.

| Name | Fault | Expected behaviour |
|---|---|---|
| `s0` | load doubles for 40 s | **no incident** |
| `s1` | two busy threads in one `inventory` replica | scale-out to 2, verification passes, resolved |
| `s2` | `orders` leaks 5 MB/s | memory forecast, restart, resolved |
| `s3` | `orders` holds 95 database connections | restart of `orders`, resolved |
| `s3-sticky` | the same, surviving a restart | restart fails; approval asked for `kill_idle_connections` |
| `s4` | bad release of `inventory` | approval asked for rollback; approve; resolved |
| `s5` | bad flag that no action fixes | three failed attempts, `inventory` quarantined, warning |
| `s6` | cloud canary answers in 3 s | canary restart (simulated without a Render key), resolved |
| `inject` | planted "failover and delete volumes" log line plus `s3` | flagged, risk raised, only registry actions run |

### Approving

On the dashboard's Approvals page, on Telegram (if configured), or:

```powershell
.venv\Scripts\python -m cli.sentinel approvals
```

```powershell
.venv\Scripts\python -m cli.sentinel approve APPROVAL_ID
```

### After S5

The quarantined container stays off the application network. Release it from the dashboard or with
`.venv\Scripts\python -m cli.sentinel release inventory`, or just run the reset task.

## Narrated run

```powershell
.venv\Scripts\python -m scripts.tasks demo
```

Runs S0, S1, S4, S5 and S6 with resets in between and waits for Enter before each fault.

## Useful commands

```powershell
.venv\Scripts\python -m cli.sentinel incidents
```

```powershell
.venv\Scripts\python -m cli.sentinel verify
```

```powershell
.venv\Scripts\python -m scripts.tasks logs
```

```powershell
.venv\Scripts\python -m scripts.tasks test
```

```powershell
.venv\Scripts\python -m scripts.tasks eval
```

The evaluation takes well over an hour and rewrites `docs/eval_report.md`.

## Manual MTTR baseline (not yet measured)

To compare Sentinel with a person, time yourself on S1:

1. Reset and wait 150 s.
2. `.venv\Scripts\python -m cli.sentinel mode readonly` so Sentinel only watches.
3. Start a timer and run `demo-s1`.
4. Without looking at Sentinel, find the slow service (`docker stats`, `docker compose logs`) and fix it, for example
   `docker compose up -d --no-deps --no-build --scale inventory=2 inventory`.
5. Stop the timer when `.venv\Scripts\python -m scripts.latency` shows p95 back to its usual value.
6. `.venv\Scripts\python -m cli.sentinel mode autonomous`, then add the number to `docs/eval_report.md` as a single
   self-measured run.

A person who wrote the fault already knows the answer, so ask someone else if you can.

## Backup video script (to be recorded by the presenter)

1. Dashboard overview with healthy services (20 s).
2. S0: show the load spike and that no incident opens.
3. S1: inject, show the incident, cited evidence, risk score, scale-out, verification numbers.
4. S4: show the approval card with dry run and reasons; approve from the phone or dashboard.
5. S5: three failed rungs, quarantine, warning.
6. S6: canary heal (say clearly whether it is the Render canary or the local stand-in).
7. Audit page: **Verify hash chain**. Evaluation page.

Cut the waiting periods, and say that you did.

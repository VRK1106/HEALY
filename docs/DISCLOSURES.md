# Disclosures

## Authorized environment

Sentinel acts only on containers of the author's own Docker Compose project (`com.docker.compose.project=sentinel-demo`)
on the author's laptop, and, once configured, on Render service ids listed in its own configuration. It refuses to act
on its own containers. All faults are injected into the bundled demo application. No third-party system is probed,
scanned or changed.

## AI coding assistance

The code, tests and documentation in this repository were written with substantial help from an AI coding assistant,
**Anthropic's Claude (Claude Code)**, working from the author's project research document. Commits carry a
co-author line saying so.

## Models and services

| Used for | Item | Exercised live? |
|---|---|---|
| Triage, reporting | Ollama, Qwen3.5 4B | yes, locally |
| Embeddings | nomic-embed-text | yes, locally |
| Local root-cause fallback | Qwen3.5 9B | no, not pulled |
| Root cause, votes, reporting, judge | Adaption (`sentinel-ops` stack on Qwen3.5, DeepSeek V4 Flash, GLM-5.2), Adaptive Data | no, no key |
| Planner, injection filter | Groq (gpt-oss-120b, Llama Prompt Guard 2) | no, no key |
| Fallbacks | OpenRouter, NVIDIA NIM | no, no key |
| Cloud hosting, canary healing | Render | no, not deployed |
| Cloud database | Supabase Postgres | no, not connected (SQLite used) |
| Approvals and warnings | Telegram Bot API | no, no token |

## Software

LangGraph (with its SQLite checkpointer), FastAPI, Uvicorn, Jinja2, htmx (loaded from the unpkg CDN), Pydantic, httpx,
Drain3, SciPy, NumPy, NetworkX, Docker SDK for Python, Docker Compose, tecnativa/docker-socket-proxy, PostgreSQL, Redis
6, psycopg, redis-py, prometheus-client, PyYAML, python-multipart, pytest, the `adaption` SDK. Versions are pinned in
`requirements.txt`; licences are those of each project.

## Prior art

Ideas borrowed or compared against, none of their code copied:

- HolmesGPT, Keep, Netdata (anomaly consensus, alert correlation)
- RCAEval and BARO (robust-statistics root-cause scoring), OpenRCA
- Flow-of-Action (procedure-guided agents)
- Kayenta / Spinnaker automated canary analysis (statistical verification)
- Meta's FBAR (ordered remediation), Envoy outlier ejection (limits on isolation)
- OWASP LLM06 and the OWASP Agentic Top 10; Google SRE book on automation failures
- **GuardedAct** ([arXiv:2609.11264](https://arxiv.org/pdf/2609.11264)), which already studies blast-radius-aware
  risk gating of agent actions. Sentinel's Risk Guard is **not** claimed as a new idea.
- Datadog Bits AI. Datadog announced fully autonomous remediation on 30 November 2026
  ([press release](https://www.datadoghq.com/newsroom/press-releases/datadog-makes-operations-fully-autonomous-with-new-bits-ai-capabilities-and-ai-control-plane/));
  see also its [remediation docs](https://docs.datadoghq.com/bits_ai/bits_remediation/),
  [infrastructure operations post](https://www.datadoghq.com/blog/bits-infrastructure-operations/),
  [Forrester's commentary](https://www.forrester.com/blogs/from-watchdog-to-working-dog-datadog-and-the-expanding-control-layer/)
  and [IT Brief's coverage](https://itbrief.co.uk/story/datadog-gives-bits-ai-autonomy-adds-control-plane).
  Sentinel is a small student-scale system and is not comparable in scope. What it shows is one fully inspectable loop:
  deterministic risk policy, automatic statistical verification, alternative actions, and quarantine.

## Data

No external dataset is used. The links above are reading sources. The knowledge base starts from a small hand-written
synthetic seed. Adaptive Data rows, if fetched later, are synthetic and must be presented as synthetic.

## Evaluation honesty

Scenarios are self-authored, few and run on one machine. The evaluation harness approves risky actions in place of a
human. No manual-recovery baseline has been measured.

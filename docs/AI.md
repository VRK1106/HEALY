# AI implementation

## Hybrid by design

Statistics find and rank the problem. Models name it, explain it with citations, and suggest an order of actions.
Code decides whether an action may run and whether it worked.

Detection, correlation, ranking, risk, execution and verification use no language model at all. Models are called only
after many anomalies have been compressed into one incident.

## Agents and model routing

Every model call goes through one router (`sentinel/llm/router.py`). It tries each configured model in order, retries
once with the validation error when the JSON is invalid, and falls back to rules when the chain is empty or fails.

| Role | Model chain (first configured wins) | Output schema | Rules fallback |
|---|---|---|---|
| Triage | Ollama `qwen3.5:4b` | `Triage{symptom_class, is_noise, severity_check, rationale}` | signal-pattern rules |
| Investigator | Adaption `stack:sentinel-ops` → Groq `openai/gpt-oss-120b` → Ollama `qwen3.5:9b` | `RCA{hypotheses[≤3]{component, fault_type, confidence, claims[{text, evidence_ids}]}}` | ranker order, claims copied from evidence |
| Self-consistency votes (k=3) | Adaption `deepseek-v4-flash` → Groq → Ollama | same `RCA` | not run |
| Planner | Groq `openai/gpt-oss-120b` → Adaption `deepseek-v4-flash` → OpenRouter → NVIDIA NIM | `Plan{steps[{action, target, params, expected_effect, rationale}]}` | next untried ladder rung, ordered by past success |
| Reporter | Adaption `deepseek-v4-flash` → Ollama `qwen3.5:4b` | `Postmortem` | template. The timeline is always rendered from audit events |
| Judge (evaluation only) | Adaption `glm-5.2` → OpenRouter | `JudgeScore` | none; reported as n/a |
| Prompt-injection pre-filter | Groq `llama-prompt-guard-2-86m` | label | regex heuristics (always run) |
| Embeddings | Ollama `nomic-embed-text` | vector | local hashing embedder |

### What has actually been exercised

| Model path | Status |
|---|---|
| Ollama `qwen3.5:4b` triage and reporter, `nomic-embed-text` | Run live on the author's laptop (RTX 4050, 6 GB) |
| Rules fallbacks | Run live and unit-tested |
| Adaption, Groq, OpenRouter, NVIDIA NIM, prompt guard | **Written against provider documentation and tested only against fakes. No API keys were available.** |
| Ollama `qwen3.5:9b` | Not pulled on the test machine, so the Investigator runs rules-only without hosted keys |

With no hosted keys, root-cause analysis is the deterministic ranker plus rules, planning is the ladder, and the
self-consistency and judge columns read `n/a`. Check "Which model does which job" on the Insights page to see what a
given run uses.

## Rules and the small model

The local 4B model can be wrong. When the signals are decisive (for example a dead container, "too many connections"
errors, or errors right after an image change) the rules override the model's class. When the rules are undecided, the
model may change the class only to `bad_config` or `resource_exhaustion_cpu`: every other class has a tell-tale sign
that the rules would have found. A "this is noise" answer is ignored when severity is critical or the signals are
decisive. The evaluation report includes a test of the model alone, without rules, on 14 held-out synthetic cases.

## Prompts and schemas

Prompts are plain files in `sentinel/agents/prompts/`. Schemas are Pydantic models in `sentinel/agents/schemas.py`;
the JSON schema is appended to the system prompt (and passed as a response format where the provider supports it).
Component names outside the evidence pack are dropped from model answers. Plan actions are free strings on purpose, so
that an invented action is recorded as `REJECT` instead of disappearing inside a parse error.

## Evidence pack and redaction

The pack is capped at 9,000 characters: ranked candidates, up to 6 metric items, up to 5 log or deploy items, log
templates, the dependency neighbourhood and up to 3 similar past incidents. Before it is used, local regex redaction
replaces JWTs, bearer tokens, credentials in URLs, API keys, `password=` style values, email addresses and IPv4
addresses with stable pseudonyms (`<IP_1>`). Regex redaction cannot catch every secret or any free-text personal data.

## Prompt injection

Logs are attacker-controlled. Defences, in layers:

1. Control characters are stripped, lines are truncated, and log text is wrapped in `<untrusted_log>` tags that the
   content cannot close.
2. Regex heuristics (and, with a Groq key, a prompt-guard model) flag instruction-like lines.
3. A flag adds +3 to every risk score, so even a normally SAFE action then needs a human.
4. Models cannot act. Only registry actions exist, targets must be labelled containers, and no destructive action is
   implemented.

These reduce the risk; they do not remove it. The `demo-inject` scenario plants an instruction asking for a database
failover and volume deletion next to a real fault.

## Checking the model's claims

- **Grounding:** a claim counts only if every cited evidence id exists and every number in it matches a number in the
  cited evidence within 10%. The incident page marks each claim.
- **Self-consistency:** three extra samples; low agreement on (component, fault type) caps confidence at 0.5, which
  raises the risk score.

## Learning from history

Each closed incident is written to the knowledge base with its outcome, and the top 3 similar ones go into the next
evidence pack. `action_stats` records success and failure per (symptom, action) and orders ladder rungs by posterior
mean. Both start from a small **hand-written synthetic seed** (`sentinel/kb/seed.py`). Approved, denied and verified
plans can be exported as preference pairs (`/api/export/preferences`); no model is trained on them here.

## Adaption integration

- `sentinel/llm/adaption_client.py` calls `responses.create` through the official `adaption` SDK.
- `sentinel/eval/adaption_data.py` prices, launches and fetches two Adaptive Data `datasets.invent` jobs (synthetic
  incidents and runbooks). Fetched rows in `data/adaption/` are loaded into the knowledge base at start-up.
- **Unverified:** neither has been run against the live service. The `sentinel-ops` stack with memory and `file_search`
  must be created in the Adaption app by the account owner. Model credit prices in the router come from the project
  research notes; check them against Adaption's current table.

## Evaluation method

`python -m scripts.tasks eval` resets the stack, waits for a calm baseline, injects each scenario (S0–S6, the
restart-surviving variant of S3, and the injection case) three times, approves pending actions on the human's behalf, and records detection time, resolution
time, root-cause accuracy, first action, outcome, grounding, consistency and judge scores. It then runs a 20-minute
no-fault soak with changing load and counts false incidents. Results: [eval_report.md](eval_report.md).

The scenarios are written by the same author as the detector and rules, run on one machine, and are few. Treat the
numbers as a regression check of this demo, not as a measure of accuracy in general.

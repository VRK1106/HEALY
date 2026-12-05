# Cloud setup

**Status: not deployed yet.** No Render, Supabase, Telegram, Groq or Adaption account was connected while this was
built. The cloud code is exercised locally through the `control` and `canary` containers and through tests with fake
Render and Telegram APIs. Follow these steps to deploy it, then record the URLs here.

| Item | URL |
|---|---|
| Control plane | _not deployed_ |
| Cloud canary | _not deployed_ |

## 1. Push the repository

Render deploys from a Git repository. Push this folder to a GitHub repository you own. `.env` and `data/` are ignored
by Git; check `git status` before pushing.

## 2. Supabase (state for the control plane)

1. Create a project.
2. Copy the **pooled** connection string (transaction pooler).
3. Nothing to run by hand: the control plane applies `control_plane/schema.sql` at start-up.

Without `SUPABASE_DB_URL` the control plane uses SQLite on Render's temporary disk and loses data on every restart.

## 3. Telegram (approvals and warnings)

1. Create a bot with @BotFather and copy the token.
2. Find your numeric user id (for example with @userinfobot).
3. Send your bot a message once, so it may write to you.

The user id list is the access control: anyone else pressing a button is refused.

## 4. Render

1. New → Blueprint → your repository. Set the blueprint path to `control_plane/render.yaml`.
2. Enter `SUPABASE_DB_URL`, `TELEGRAM_BOT_TOKEN` and `TELEGRAM_ALLOWED_IDS` when asked.
3. After the deploy, open both services' environment pages and copy the generated `CONTROL_TOKEN` and `CHAOS_TOKEN`.
4. Create an API key in the account settings and copy the canary's service id (`srv-...`).

The blueprint has not been applied to a real Render account yet. If the canary build fails, check that the `SERVICE`
variable reached the Docker build as a build argument.

A Render API key can act on everything in the account. Sentinel only calls restart, list deploys and rollback on
`RENDER_CANARY_ID`, but the key itself is not limited to that. Use a workspace with nothing else in it.

## 5. Point the laptop at the cloud

In `.env` (never commit it):

```
CONTROL_URL=https://<your-control>.onrender.com
CONTROL_TOKEN=<value from Render>
CONTROL_PUBLIC_URL=https://<your-control>.onrender.com
CANARY_URL=https://<your-canary>.onrender.com
CANARY_PUBLIC_URL=https://<your-canary>.onrender.com
CHAOS_TOKEN=<value from Render>
RENDER_API_KEY=<key>
RENDER_CANARY_ID=srv-...
TELEGRAM_BOT_TOKEN=<token>
TELEGRAM_ALLOWED_IDS=<your id>
```

Then recreate the core:

```powershell
docker compose up -d --force-recreate sentinel-core
```

`CONTROL_URL` is what the agent uses; `CONTROL_PUBLIC_URL` and `CANARY_PUBLIC_URL` are what the demo commands and CLI
use from your shell.

## 6. Check it

1. Open the control URL: the header should show the agent online.
2. Sign in with `CONTROL_TOKEN`. Without it the dashboard is read-only.
3. Run `python -m scripts.tasks demo-s6`. Expect a `render_restart` that passes verification.
4. Stop `sentinel-core` for more than 60 s and expect the watchdog message on Telegram. Start it again.

## What stays on the laptop, and what leaves it

The agent needs the Docker API, so it runs next to the application. All traffic to the cloud is outbound from the
laptop. The control plane receives incidents (including the redacted evidence pack and evidence text), audit events,
approvals, a health snapshot and the knowledge base. **Audit events and evidence shown on the dashboard are readable
by anyone who has the URL**; only writes need the token. Do not point Sentinel at an application with real user data
without adding read authentication.

## Cost and free-tier limits

Render free services sleep after 15 minutes without traffic and take about a minute to wake; the agent's 2-second
polling keeps the control plane awake. Free instances cannot scale beyond one, so scale-out is demonstrated locally
only. Check current Render and Supabase limits before relying on them.

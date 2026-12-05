"""Cloud control plane: incident mirror, dashboard, approval and command queue, agent watchdog.

Anyone may read. Every write needs CONTROL_TOKEN; with no token configured the service is read-only.
"""
import hashlib
import hmac
import json
import os
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from sentinel.audit.events import verify_rows
from sentinel.kb.stats import preference_pairs, table
from sentinel.notify.telegram_bot import Telegram

from . import charts, words
from .db import Database
from .watchdog import SILENCE_S, Watchdog

ROOT = Path(__file__).parent
COOKIE = "sentinel_session"
COMMANDS = ("approve", "deny", "release", "mode", "reset")


class SyncBody(BaseModel):
    chain: str = ""
    events: list[dict] = Field(default_factory=list)
    incidents: list[dict] = Field(default_factory=list)
    approvals: list[dict] = Field(default_factory=list)
    snapshot: dict = Field(default_factory=dict)
    knowledge: dict | None = None
    backlog: int = 0


class CommandBody(BaseModel):
    kind: str
    data: dict = Field(default_factory=dict)
    by: str = "api"


class Ack(BaseModel):
    ok: bool
    error: str = ""


class EvalBody(BaseModel):
    kind: str
    data: dict


def create_app(db: Database | None = None, token: str | None = None, notifier=None) -> FastAPI:
    db = db or Database(os.getenv("DATABASE_URL") or os.getenv("SUPABASE_DB_URL", ""),
                        os.getenv("CONTROL_DB_PATH", "data/control.db"))
    token = os.getenv("CONTROL_TOKEN", "") if token is None else token
    notifier = notifier or Telegram(os.getenv("TELEGRAM_BOT_TOKEN", ""), os.getenv("TELEGRAM_ALLOWED_IDS", ""))
    watchdog = Watchdog(db, notifier.send)
    stop = threading.Event()

    @asynccontextmanager
    async def lifespan(_app):
        watchdog.start(stop)
        yield
        stop.set()

    app = FastAPI(title="Sentinel control plane", version="1.0", lifespan=lifespan)
    app.state.db, app.state.watchdog = db, watchdog
    app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
    pages = Jinja2Templates(directory=ROOT / "templates")
    pages.env.globals.update(trend=charts.trend, latency_chart=charts.latency_chart,
                             topology=charts.topology, signal_chart=charts.signal_chart,
                             service_bars=charts.service_bars, usage_chart=charts.usage_chart,
                             gauge=charts.gauge, words=words, now=time.time)
    pages.env.filters["clock"] = lambda ts: time.strftime("%H:%M:%S", time.gmtime(ts)) if ts else "-"
    pages.env.filters["fromjson"] = json.loads

    def session_value() -> str:
        return hmac.new(token.encode(), b"sentinel-session", hashlib.sha256).hexdigest()

    def signed_in(request: Request) -> bool:
        if not token:
            return False
        header = request.headers.get("authorization", "")
        if header.startswith("Bearer ") and hmac.compare_digest(header[7:].encode(), token.encode()):
            return True
        return hmac.compare_digest(request.cookies.get(COOKIE, "").encode(), session_value().encode())

    def require(request: Request):
        if not signed_in(request):
            raise HTTPException(401, "a valid token is required for this")

    def loads(rows):
        return [json.loads(r["data"]) for r in rows]

    def incidents(limit=100):
        return loads(db.query("SELECT data FROM incidents ORDER BY updated DESC LIMIT ?", (limit,)))

    def incident(iid):
        rows = db.query("SELECT data FROM incidents WHERE id=?", (iid,))
        if not rows:
            raise HTTPException(404, "no such incident")
        return json.loads(rows[0]["data"])

    def chain():
        return db.get("chain")

    def events(iid=None, limit=500, actor=None):
        sql, args = "SELECT * FROM events WHERE chain=?", [chain()]
        if iid:
            sql, args = sql + " AND incident_id=?", [*args, iid]
        if actor:
            sql, args = sql + " AND actor LIKE ?", [*args, f"{actor}%"]
        return db.query(sql + " ORDER BY id DESC LIMIT ?", (*args, limit))[::-1]

    def approvals():
        return loads(db.query("SELECT data FROM approvals ORDER BY created DESC LIMIT 50"))

    def snapshot():
        return json.loads(db.get("snapshot", "{}"))

    def knowledge():
        return json.loads(db.get("knowledge", "{}"))

    def health():
        age = watchdog.age()
        return {"online": age is not None and age <= SILENCE_S, "age_s": None if age is None else round(age, 1),
                "backlog": int(db.get("backlog", "0") or 0), "snapshot": snapshot()}

    def queue(kind: str, data: dict, by: str) -> str:
        if kind not in COMMANDS:
            raise HTTPException(422, "unknown command")
        cid = uuid.uuid4().hex
        db.run("INSERT INTO commands (id,created,kind,data,issued_by) VALUES (?,?,?,?,?)",
               (cid, time.time(), kind, json.dumps(data), by[:40]))
        return cid

    def last_id(chain_id: str) -> int:
        rows = db.query("SELECT MAX(id) AS last FROM events WHERE chain=?", (chain_id,))
        return rows[0]["last"] or 0

    # ------------------------------------------------------------ agent
    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.get("/api/agent/cursor", dependencies=[Depends(require)])
    def cursor(chain: str = ""):
        return {"last": last_id(chain)}

    @app.post("/api/agent/sync", dependencies=[Depends(require)])
    def sync(body: SyncBody):
        db.put("heartbeat", str(time.time()))
        db.put("backlog", str(body.backlog))
        db.put("snapshot", json.dumps(body.snapshot))
        if body.chain:
            db.put("chain", body.chain)
        for e in body.events:
            db.run("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT (chain,id) DO NOTHING",
                   (body.chain, e["id"], e["ts"], e["incident_id"], e["type"], e["actor"], e["payload_json"],
                    e["prev_hash"], e["hash"]))
        for r in body.incidents:
            db.run("INSERT INTO incidents VALUES (?,?,?) ON CONFLICT (id) DO UPDATE SET "
                   "updated=excluded.updated, data=excluded.data", (r["id"], r.get("updated", 0), json.dumps(r)))
        for a in body.approvals:
            db.run("INSERT INTO approvals VALUES (?,?,?,?) ON CONFLICT (id) DO UPDATE SET "
                   "status=excluded.status, data=excluded.data", (a["id"], a["created"], a["status"], json.dumps(a)))
        if body.knowledge is not None:
            db.put("knowledge", json.dumps(body.knowledge))
        return {"last": last_id(body.chain)}

    @app.get("/api/commands", dependencies=[Depends(require)])
    def pending_commands():
        rows = db.query("SELECT * FROM commands WHERE done IS NULL ORDER BY created LIMIT 20")
        return {"commands": [{"id": r["id"], "kind": r["kind"], "data": json.loads(r["data"]), "by": r["issued_by"]}
                             for r in rows]}

    @app.post("/api/commands/{cid}/ack", dependencies=[Depends(require)])
    def ack(cid: str, body: Ack):
        db.run("UPDATE commands SET done=?, ok=?, error=? WHERE id=?", (time.time(), int(body.ok), body.error, cid))
        return {"ok": True}

    # ------------------------------------------------------------ public read API and token-gated writes
    @app.post("/api/commands", dependencies=[Depends(require)])
    def create_command(body: CommandBody):
        return {"id": queue(body.kind, body.data, body.by)}

    @app.get("/api/commands/{cid}")
    def command_status(cid: str):
        rows = db.query("SELECT id,kind,done,ok,error FROM commands WHERE id=?", (cid,))
        if not rows:
            raise HTTPException(404, "no such command")
        return rows[0]

    @app.get("/api/health")
    def api_health():
        return health()

    @app.get("/api/incidents")
    def api_incidents(limit: int = 100):
        return {"incidents": incidents(min(limit, 500))}

    @app.get("/api/incidents/{iid}")
    def api_incident(iid: str):
        return {"incident": incident(iid), "events": events(iid)}

    @app.get("/api/approvals")
    def api_approvals():
        return {"approvals": approvals()}

    @app.get("/api/events")
    def api_events(limit: int = 500):
        return {"events": events(limit=min(limit, 5000))}

    @app.get("/api/verify-chain")
    def api_verify():
        ok, detail = verify_rows(db.query("SELECT * FROM events WHERE chain=? ORDER BY id", (chain(),)))
        return {"ok": ok, "detail": detail}

    @app.get("/api/export/preferences")
    def export_preferences():
        lines = [json.dumps(p) for p in preference_pairs(incidents(500))]
        return PlainTextResponse("\n".join(lines), media_type="application/x-ndjson")

    @app.get("/api/evals")
    def api_evals():
        return {"evals": [{**r, "data": json.loads(r["data"])} for r in
                          db.query("SELECT * FROM evals ORDER BY ts DESC LIMIT 500")]}

    @app.post("/api/evals", dependencies=[Depends(require)])
    def add_eval(body: EvalBody):
        db.run("INSERT INTO evals VALUES (?,?,?,?)", (uuid.uuid4().hex, time.time(), body.kind, json.dumps(body.data)))
        return {"ok": True}

    # ------------------------------------------------------------ dashboard
    def page(request: Request, name: str, **data):
        waiting = [a for a in approvals() if a["status"] == "pending"]
        return pages.TemplateResponse(request, name, {"health": health(), "writer": signed_in(request),
                                                      "read_only": not token, "waiting": waiting, **data})

    @app.get("/", response_class=HTMLResponse)
    def overview(request: Request):
        everything = incidents()
        open_ones = sorted((i for i in everything if i.get("phase") in ("active", "held")),
                           key=lambda i: (i.get("phase") != "active", -i.get("priority", 0)))
        fixed = [i for i in everything if i.get("status") == "RESOLVED"]
        times = sorted(t for i in fixed if (t := words.elapsed(i, "resolved")) is not None)
        return page(request, "overview.html", incidents=open_ones, total=len(everything), resolved=len(fixed),
                    median_fix=times[len(times) // 2] if times else None,
                    recent=[e for e in events(limit=60)[::-1] if e["type"] != "ANOMALY_DETECTED"][:12],
                    approvals=approvals(), quarantine=[
                        name for name, s in (snapshot().get("services") or {}).items() if s.get("quarantined")])

    @app.get("/incidents", response_class=HTMLResponse)
    def incident_list(request: Request):
        return page(request, "incidents.html", incidents=incidents(200))

    @app.get("/incidents/{iid}", response_class=HTMLResponse)
    def detail(request: Request, iid: str):
        record = incident(iid)
        return page(request, "incident.html", i=record, events=events(iid),
                    approvals=[a for a in approvals() if a["incident_id"] == iid],
                    usage=[u for u in knowledge().get("usage", []) if u["incident_id"] == iid])

    @app.get("/incidents/{iid}/postmortem.md")
    def postmortem(iid: str):
        return PlainTextResponse(incident(iid).get("postmortem") or "Not written yet.", media_type="text/markdown",
                                 headers={"content-disposition": f'attachment; filename="{iid}.md"'})

    @app.get("/audit", response_class=HTMLResponse)
    def audit(request: Request, actor: str = "", check: bool = False):
        return page(request, "audit.html", events=events(limit=300, actor=actor or None)[::-1], actor=actor,
                    chain=api_verify() if check else None)

    @app.get("/approvals", response_class=HTMLResponse)
    def approval_page(request: Request):
        return page(request, "approvals.html", approvals=approvals(),
                    incidents={i["id"]: i for i in incidents()})

    @app.get("/knowledge", response_class=HTMLResponse)
    def knowledge_page(request: Request, q: str = ""):
        known = knowledge()
        words = q.lower().split()
        docs = known.get("docs", [])
        if words:
            docs = sorted((d for d in docs if any(w in d["text"].lower() for w in words)),
                          key=lambda d: -sum(w in d["text"].lower() for w in words))
        return page(request, "knowledge.html", docs=docs[:60], stats=table(known.get("action_stats", [])), q=q)

    @app.get("/insights", response_class=HTMLResponse)
    def insights(request: Request):
        totals: dict[tuple, dict] = {}
        for u in knowledge().get("usage", []):
            row = totals.setdefault((u["incident_id"], u["model"]),
                                    {"incident": u["incident_id"], "model": u["model"], "in": 0, "out": 0, "credits": 0})
            row["in"] += u["tokens_in"]
            row["out"] += u["tokens_out"]
            row["credits"] += u["credits"]
        return page(request, "insights.html", usage=list(totals.values())[:60])

    @app.get("/evaluation", response_class=HTMLResponse)
    def evaluation(request: Request):
        rows = api_evals()["evals"]
        latest = {kind: next((r["data"] for r in rows if r["kind"] == kind), None) for kind in ("scenarios", "soak")}
        return page(request, "evaluation.html", **latest)

    @app.post("/login")
    def login(request: Request, value: str = Form(alias="token")):
        if not token or not hmac.compare_digest(value.encode(), token.encode()):
            return JSONResponse({"detail": "wrong token"}, status_code=401)
        reply = RedirectResponse("/", status_code=303)
        secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
        reply.set_cookie(COOKIE, session_value(), httponly=True, samesite="strict", secure=secure, max_age=43200)
        return reply

    @app.post("/ui/command", dependencies=[Depends(require)])
    def ui_command(request: Request, kind: str = Form(), approval_id: str = Form(""), component: str = Form(""),
                   mode: str = Form("")):
        data = {k: v for k, v in (("approval_id", approval_id), ("component", component), ("mode", mode)) if v}
        queue(kind, data, "dashboard-operator")
        back = request.headers.get("referer", "/")
        return RedirectResponse("/" + back.split("/", 3)[-1] if back.count("/") >= 3 else "/", status_code=303)

    return app


def app_factory() -> FastAPI:
    return create_app()

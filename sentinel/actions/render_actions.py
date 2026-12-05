"""Cloud canary healing through Render's public API. Without a key a clearly labelled local
stand-in restarts the compose canary instead."""
import time

import httpx

from ..config import CLOUD_SERVICE
from .base import Action, ActionResult

API = "https://api.render.com/v1"


def configured(settings) -> bool:
    return bool(settings.render_api_key and settings.render_canary_id)


class RenderClient:
    def __init__(self, settings, transport=None):
        self.service = settings.render_canary_id
        self.http = httpx.Client(base_url=API, timeout=20, transport=transport,
                                 headers={"Authorization": f"Bearer {settings.render_api_key}"})

    def restart(self):
        self.http.post(f"/services/{self.service}/restart").raise_for_status()

    def deploys(self) -> list[dict]:
        reply = self.http.get(f"/services/{self.service}/deploys", params={"limit": 20}).raise_for_status()
        return [item.get("deploy", item) for item in reply.json()]

    def previous_good(self) -> tuple[str, str]:
        """(current live deploy id, last earlier deploy that had gone live)."""
        found = self.deploys()
        live = next((d["id"] for d in found if d.get("status") == "live"), "")
        earlier = next((d["id"] for d in found if d.get("status") == "deactivated"), "")
        return live, earlier

    def rollback(self, deploy_id: str):
        self.http.post(f"/services/{self.service}/rollback", json={"deployId": deploy_id}).raise_for_status()


class RenderRestart(Action):
    name, base, targets = "render_restart", 1, (CLOUD_SERVICE,)

    def plan(self, target, params):
        if configured(self.env.settings):
            return f"POST /v1/services/{self.env.settings.render_canary_id}/restart on Render."
        return "SIMULATED (no Render key): restart the local canary container."

    def apply(self, target, params):
        live = configured(self.env.settings)
        try:
            if live:
                self.env.render.restart()
            else:
                for r in self.env.host.of(CLOUD_SERVICE):
                    self.env.host.container(r.id).restart(timeout=10)
        except Exception as exc:
            return ActionResult(False, error=f"{type(exc).__name__}: {exc}")
        time.sleep(self.env.render_wait_s if live else 2)
        return ActionResult(True, {}, {"mode": "render" if live else "SIMULATED local restart"})


class RenderRollback(Action):
    name, base, targets = "render_rollback", 3, (CLOUD_SERVICE,)

    def plan(self, target, params):
        if not configured(self.env.settings):
            return "SIMULATED (no Render key): there is no cloud deploy history, so this will report failure."
        live, earlier = self.env.render.previous_good()
        return f"Roll the Render canary back from {live or '?'} to {earlier or 'none'}. Rollback path: roll forward."

    def apply(self, target, params):
        if not configured(self.env.settings):
            return ActionResult(False, error="no Render deploy history without RENDER_API_KEY")
        try:
            live, earlier = self.env.render.previous_good()
            if not earlier:
                return ActionResult(False, error="no earlier good deploy")
            self.env.render.rollback(earlier)
        except Exception as exc:
            return ActionResult(False, error=f"{type(exc).__name__}: {exc}")
        time.sleep(self.env.render_wait_s)
        return ActionResult(True, {"deploy": live}, {"deploy": earlier}, undo={"deploy": live})

    def undo(self, target, token):
        self.env.render.rollback(token["deploy"])

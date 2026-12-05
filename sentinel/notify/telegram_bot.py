"""Long-polling Telegram bot: approval cards with two buttons, and warnings. Needs no public URL."""
import logging

import httpx

log = logging.getLogger("telegram")


class Telegram:
    def __init__(self, token: str, allowed: str, base: str = "https://api.telegram.org", transport=None):
        self.allowed = {int(x) for x in allowed.replace(" ", "").split(",") if x.lstrip("-").isdigit()}
        self.http = httpx.Client(base_url=f"{base}/bot{token}/", timeout=35, transport=transport) if token else None
        self.offset = 0

    @property
    def enabled(self) -> bool:
        return bool(self.http and self.allowed)

    def call(self, method: str, **body):
        # The URL carries the bot token, so errors are reported by type only.
        try:
            return self.http.post(method, json=body).raise_for_status().json().get("result")
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("telegram %s failed: %s", method, type(exc).__name__)
            return None

    def send(self, text: str, approval_id: str = "") -> None:
        if not self.enabled:
            return
        extra = {}
        if approval_id:
            extra["reply_markup"] = {"inline_keyboard": [[
                {"text": "Approve", "callback_data": f"a:{approval_id}"},
                {"text": "Deny", "callback_data": f"d:{approval_id}"}]]}
        for chat in self.allowed:
            self.call("sendMessage", chat_id=chat, text=text[:3900], **extra)

    def poll(self, resolve, wait: int = 25) -> None:
        """resolve(approval_id, approve, by, channel) -> bool (False when already decided or expired)."""
        for update in self.call("getUpdates", offset=self.offset, timeout=wait,
                                allowed_updates=["callback_query"]) or []:
            self.offset = update["update_id"] + 1
            query = update.get("callback_query")
            if query:
                self.handle(query, resolve)

    def handle(self, query: dict, resolve) -> None:
        user = query.get("from", {})
        if user.get("id") not in self.allowed:          # the allowlist is the access control
            self.call("answerCallbackQuery", callback_query_id=query["id"], text="Not authorised")
            return
        kind, _, approval_id = query.get("data", "").partition(":")
        if kind not in ("a", "d") or not approval_id:
            return
        name = user.get("username") or str(user.get("id"))
        accepted = resolve(approval_id, kind == "a", name, "telegram")
        verdict = ("Approved" if kind == "a" else "Denied") if accepted else "Already decided or expired"
        self.call("answerCallbackQuery", callback_query_id=query["id"], text=verdict)
        message = query.get("message")
        if message:
            self.call("editMessageText", chat_id=message["chat"]["id"], message_id=message["message_id"],
                      text=f"{message.get('text', '')[:3700]}\n\n{verdict} by @{name}")

"""Who watches the watcher: alert when the laptop agent stops reporting."""
import logging
import threading
import time

SILENCE_S = 60
log = logging.getLogger("watchdog")


class Watchdog:
    def __init__(self, db, notify):
        self.db, self.notify, self.alerted = db, notify, False

    def age(self) -> float | None:
        last = float(self.db.get("heartbeat", "0") or 0)
        return time.time() - last if last else None

    def check(self) -> str:
        age = self.age()
        if age is None:
            return ""
        if age > SILENCE_S and not self.alerted:
            self.alerted = True
            self.notify(f"WARNING: the Sentinel laptop agent has been silent for {age:.0f} s. "
                        "Nothing is watching or healing right now.")
            return "alert"
        if age <= SILENCE_S and self.alerted:
            self.alerted = False
            self.notify("Sentinel laptop agent is back online.")
            return "recovered"
        return ""

    def start(self, stop: threading.Event) -> None:
        def run():
            while not stop.wait(5):
                try:
                    self.check()
                except Exception:
                    log.exception("watchdog check failed")
        threading.Thread(target=run, daemon=True).start()

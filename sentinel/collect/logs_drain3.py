"""Drain3 template mining: never-seen template, rate spike, error-share jump and heartbeat silence."""
import re
import time
from collections import deque

from drain3 import TemplateMiner
from drain3.masking import MaskingInstruction
from drain3.template_miner_config import TemplateMinerConfig

from ..safety.injection import clean

SPIKE_FACTOR, SPIKE_MIN = 5.0, 20
SILENCE_S = 20
MASKS = (
    (r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "ID"),
    (r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])", "IP"),
    (r"(?<![A-Za-z_])\d+(?:\.\d+)?", "NUM"),
)


def new_miner() -> TemplateMiner:
    config = TemplateMinerConfig()
    config.masking_instructions = [MaskingInstruction(p, name) for p, name in MASKS]
    config.profiling_enabled = False
    return TemplateMiner(config=config)


class LogWatcher:
    def __init__(self, warmup_s: float = 60):
        self.warmup_s = warmup_s
        self.services: dict[str, dict] = {}

    def _state(self, service: str, now: float) -> dict:
        return self.services.setdefault(service, {
            "miner": new_miner(), "born": now, "buckets": deque(maxlen=60), "known": set(),
            "samples": {}, "last_heartbeat": 0.0, "beats": 0})

    def feed(self, service: str, lines: list[str], now: float | None = None) -> list[dict]:
        """Returns log signals for this interval: {signal, value, detail, sample}."""
        now = now or time.time()
        st = self._state(service, now)
        warm = now - st["born"] >= self.warmup_s
        counts: dict[int, int] = {}
        errors = total = 0
        signals: list[dict] = []
        for raw in lines:
            line = clean(raw.split(" ", 1)[-1] if re.match(r"\d{4}-\d\d-\d\dT", raw) else raw)
            if not line:
                continue
            result = st["miner"].add_log_message(line)
            cluster = result["cluster_id"]
            counts[cluster] = counts.get(cluster, 0) + 1
            st["samples"][cluster] = (result["template_mined"], line)
            total += 1
            errors += line.startswith(("ERROR", "CRITICAL", "Traceback"))
            if " heartbeat " in line:
                st["last_heartbeat"], st["beats"] = now, st["beats"] + 1
            if cluster not in st["known"]:
                st["known"].add(cluster)
                if warm and line.startswith(("ERROR", "CRITICAL", "WARNING", "Traceback")):
                    signals.append(self._signal("log_new_template", 1, st, cluster))
        history = list(st["buckets"])
        if warm and len(history) >= 6:
            for cluster, n in counts.items():
                mean = sum(b["counts"].get(cluster, 0) for b in history) / len(history)
                if n >= SPIKE_MIN and mean > 0 and n > SPIKE_FACTOR * mean:
                    signals.append(self._signal("log_rate_spike", n, st, cluster))
            past_total = sum(b["total"] for b in history)
            past_share = sum(b["errors"] for b in history) / past_total if past_total else 0
            if total >= 5 and errors / total > 0.10 and errors / total > past_share + 0.08:
                worst = max((c for c in counts if st["samples"][c][1].startswith("ERROR")),
                            key=counts.get, default=None)
                if worst is not None:
                    signals.append(self._signal("log_error_share", errors / total, st, worst))
        if st["beats"] >= 6 and now - st["last_heartbeat"] > SILENCE_S:
            signals.append({"signal": "log_silence", "value": now - st["last_heartbeat"],
                            "detail": "heartbeat", "sample": "heartbeat template went silent"})
        st["buckets"].append({"counts": counts, "errors": errors, "total": total})
        return signals

    @staticmethod
    def _signal(name: str, value: float, st: dict, cluster: int) -> dict:
        template, sample = st["samples"][cluster]
        return {"signal": name, "value": value, "detail": template, "sample": sample}

    def top_templates(self, service: str, limit: int = 5) -> list[dict]:
        st = self.services.get(service)
        if not st:
            return []
        recent: dict[int, int] = {}
        for bucket in list(st["buckets"])[-24:]:
            for cluster, n in bucket["counts"].items():
                recent[cluster] = recent.get(cluster, 0) + n
        ordered = sorted(recent, key=lambda c: (not st["samples"][c][1].startswith(("ERROR", "WARNING")),
                                                -recent[c]))
        return [{"template": st["samples"][c][0], "count": recent[c], "sample": st["samples"][c][1]}
                for c in ordered[:limit]]

"""Severity from how many different kinds of signal agree."""
RESOURCE = {"cpu_pct", "mem_pct", "oom_forecast"}
HEALTH = {"down", "restarts"}
ORDER = {"info": 0, "warning": 1, "critical": 2}


def severity(signals: set[str]) -> str:
    if signals & HEALTH:
        return "critical"
    if "error_rate" in signals:
        return "critical" if len(signals) > 1 else "warning"
    if "latency_p95_ms" in signals:
        return "warning"
    if {"mem_pct", "oom_forecast"} <= signals:   # high now and still climbing
        return "warning"
    return "info"                                # a lone resource or log signal never opens an incident

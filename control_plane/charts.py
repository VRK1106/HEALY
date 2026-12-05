"""Server-side SVG: metric trends, the signal field, the dependency map and small charts."""
import json
import math

from markupsafe import Markup, escape

from . import words


def _points(values, width, height, top):
    if len(values) < 2:
        return ""
    step = width / (len(values) - 1)
    return " ".join(f"{i * step:.1f},{height - 2 - (min(v, top) / top) * (height - 4):.1f}"
                    for i, v in enumerate(values))


def _ceiling(key: str, values: list[float], limit: float) -> float:
    """A fixed scale per metric, so quiet noise stays flat and trouble climbs towards the limit line."""
    if key in ("cpu_pct", "mem_pct"):
        return max(100.0, max(values))
    return max(limit * 1.25, max(values) * 1.1)


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def _attribute(value) -> str:
    return str(escape(json.dumps(value, separators=(",", ":"))))


def trend(values: list[float], key: str, service: str = "", width: int = 220, height: int = 36) -> Markup:
    if len(values) < 2:
        return Markup('<span class="chart-empty-inline">collecting data</span>')
    info = words.metric(key, values[-1], service)
    top = _ceiling(key, values, info["limit"])
    line = height - 2 - (info["limit"] / top) * (height - 4)
    shown = json.dumps([words.number(key, v) for v in values])
    raw = json.dumps([round(v, 4) for v in values])
    area = f"0,{height} " + _points(values, width, height, top) + f" {width},{height}"
    label = f"{service} {info['label']}: now {info['value']}, limit {info['limit_text']}"
    return Markup(
        f'<svg class="trend{" over" if info["over"] else ""}" viewBox="0 0 {width} {height}" '
        f'preserveAspectRatio="none" role="img" aria-label="{escape(label)}" '
        f'data-chart="trend" data-values="{escape(shown)}" data-raw="{escape(raw)}" '
        f'data-ceiling="{top:.4f}" data-key="{escape(key)}" data-service="{escape(service)}" '
        f'data-label="{escape(info["label"])}">'
        f'<line class="limit" x1="0" x2="{width}" y1="{line:.1f}" y2="{line:.1f}"/>'
        f'<polygon class="area" points="{area}"/>'
        f'<polyline points="{_points(values, width, height, top)}" pathLength="1"/>'
        f'<circle class="focus-dot" cx="{width:.1f}" cy="0" r="2.6" hidden/>'
        f'<line class="cursor" x1="0" x2="0" y1="0" y2="{height}"/></svg>')


def signal_chart(snapshot: dict, key: str = "latency_p95_ms", width: int = 760, height: int = 250,
                 limit_series: int = 6) -> Markup:
    """All services on one field, so the shape of a shared slowdown is visible in one look."""
    services = snapshot.get("services") or {}
    series: list[tuple[str, list[float]]] = []
    for name, info in services.items():
        values = [float(v) for v in ((info.get("series") or {}).get(key) or [])
                  if isinstance(v, (int, float))]
        if len(values) >= 2:
            series.append((name, values))
    if not series:
        return Markup('<div class="chart-empty"><span class="chart-empty-mark" aria-hidden="true"></span>'
                      '<strong>No signal yet</strong><p>The chart draws itself when the agent reports a few readings.</p></div>')

    series = series[:limit_series]
    count = max(len(values) for _, values in series)
    ceiling = max(max(values) for _, values in series)
    ceiling = max(ceiling * 1.08, words.METRICS[key][1] * 1.2, 1.0)
    left, right, top, bottom = 52, 14, 16, 28
    plot_w, plot_h = width - left - right, height - top - bottom

    def x(index: int) -> float:
        return left + (index / (count - 1)) * plot_w if count > 1 else left

    def y(value: float) -> float:
        return top + (1 - _clamp01(value / ceiling)) * plot_h

    grid = []
    for step in range(5):
        share = step / 4
        yy = top + (1 - share) * plot_h
        value = ceiling * share
        grid.append(f'<line class="chart-grid" x1="{left}" x2="{width - right}" y1="{yy:.1f}" y2="{yy:.1f}"/>')
        grid.append(f'<text class="chart-axis" x="{left - 9}" y="{yy + 4:.1f}" text-anchor="end">'
                    f'{escape(words.number(key, value))}</text>')

    lines, ends = [], []
    for index, (name, values) in enumerate(series):
        css = f"s{index + 1}"
        points = " ".join(f"{x(i):.1f},{y(value):.1f}" for i, value in enumerate(values))
        lines.append(f'<polyline class="chart-line {css}" pathLength="1" points="{points}"/>')
        ends.append(f'<circle class="chart-end {css}" cx="{x(len(values) - 1):.1f}" '
                    f'cy="{y(values[-1]):.1f}" r="3.1"/>')

    payload = {
        "services": [{
            "name": name,
            "values": [words.number(key, value) for value in values],
            "raw": [round(value, 4) for value in values],
        } for name, values in series],
        "ceiling": round(ceiling, 4),
        "left": left,
        "plot": plot_w,
        "top": top,
        "height": plot_h,
        "count": count,
        "offsets": [(count - 1 - i) * 5 for i in range(count)],
    }
    legend = "".join(
        f'<li><span class="chart-key s{i + 1}" aria-hidden="true"></span>{escape(name)}</li>'
        for i, (name, _) in enumerate(series))
    label = f"Response time, p95 for {', '.join(name for name, _ in series)} over the last few minutes"
    svg = (
        f'<svg class="signal-chart" viewBox="0 0 {width} {height}" role="img" aria-label="{escape(label)}" '
        f'data-chart="signal" data-series="{_attribute(payload)}">'
        f'<g class="chart-grid-group">{"".join(grid)}</g>'
        f'<line class="chart-crosshair" x1="{left}" x2="{left}" y1="{top}" y2="{height - bottom}"/>'
        f'<g class="focus-layer"></g>'
        f'{"".join(lines)}{"".join(ends)}'
        f'<text class="chart-axis chart-x" x="{left}" y="{height - 8}">earlier</text>'
        f'<text class="chart-axis chart-x" x="{width - right}" y="{height - 8}" text-anchor="end">now</text>'
        f'</svg>'
    )
    return Markup(f'{svg}<ul class="chart-legend">{legend}</ul>')


def service_bars(snapshot: dict, key: str = "latency_p95_ms") -> Markup:
    """A compact comparison of current pressure against each metric's own limit."""
    services = snapshot.get("services") or {}
    rows = []
    for name, info in services.items():
        values = (info.get("series") or {}).get(key) or []
        state = words.state(info.get("state", "green"))
        if values:
            metric = words.metric(key, values[-1], name)
            share = _clamp01(values[-1] / metric["limit"]) if metric["limit"] else 0
            width = max(2.0, share * 100)
            detail = f'{metric["value"]} of {metric["limit_text"]}'
            over = " over" if metric["over"] else ""
            bar = (
                f'<span class="pressure-track" role="meter" aria-valuemin="0" aria-valuemax="100" '
                f'aria-valuenow="{share * 100:.0f}" aria-label="{escape(name)} {escape(metric["label"])}">'
                f'<span class="pressure-fill" style="width:{width:.1f}%"></span>'
                f'<span class="pressure-mark" aria-hidden="true"></span></span>'
            )
        else:
            detail, over = "collecting", ""
            bar = '<span class="pressure-track is-empty" aria-hidden="true"></span>'
        rows.append(
            f'<li class="service-bar tone-{state["tone"]}{over}">'
            f'<div class="service-bar-head"><span class="service-bar-name">{escape(name)}</span>'
            f'<span class="service-bar-value">{escape(detail)}</span></div>{bar}'
            f'<span class="service-bar-state">{state["label"]}</span></li>')
    if not rows:
        return Markup('<p class="empty-inline">No services are reporting yet.</p>')
    return Markup(f'<ul class="service-bars">{"".join(rows)}</ul>')


def usage_chart(usage: list[dict]) -> Markup:
    """Tokens by model, grouped from the per-incident rows."""
    totals: dict[str, dict] = {}
    for row in usage:
        item = totals.setdefault(row.get("model", "unknown"),
                                 {"model": row.get("model", "unknown"), "in": 0, "out": 0,
                                  "credits": 0.0, "calls": 0})
        item["in"] += int(row.get("in") or 0)
        item["out"] += int(row.get("out") or 0)
        item["credits"] += float(row.get("credits") or 0)
        item["calls"] += 1
    if not totals:
        return Markup('<p class="empty-inline">No model calls have been recorded.</p>')
    ordered = sorted(totals.values(), key=lambda item: item["in"] + item["out"], reverse=True)[:8]
    ceiling = max((item["in"] + item["out"]) for item in ordered) or 1
    rows = []
    for item in ordered:
        total = item["in"] + item["out"]
        width = max(2.0, total / ceiling * 100)
        share_in = (item["in"] / total * 100) if total else 0
        rows.append(
            f'<li class="usage-row">'
            f'<div class="usage-head"><span class="usage-name">{escape(item["model"])}</span>'
            f'<span class="usage-total">{total:,}<small> tokens</small></span></div>'
            f'<span class="usage-track" style="width:{width:.1f}%">'
            f'<span class="usage-in" style="width:{share_in:.1f}%"></span>'
            f'<span class="usage-out" style="width:{100 - share_in:.1f}%"></span></span>'
            f'<div class="usage-note"><span class="chart-key in"></span>in {item["in"]:,}'
            f'<span class="chart-key out"></span>out {item["out"]:,}'
            f'<span class="usage-credits">{item["calls"]} call{"s" if item["calls"] != 1 else ""} · '
            f'{item["credits"]:.4f} credits</span></div></li>')
    return Markup(
        f'<figure class="usage-chart" role="img" aria-label="Tokens used by each language model">'
        f'<div class="usage-legend"><span><span class="chart-key in"></span>input</span>'
        f'<span><span class="chart-key out"></span>output</span></div>'
        f'<ul class="usage-rows">{"".join(rows)}</ul></figure>')


def gauge(value: float, limit: float, label: str, detail: str = "", described: str = "") -> Markup:
    """A small ring for one bounded number: budget left, confidence, false alarms."""
    try:
        value = float(value)
        limit = float(limit or 0)
    except (TypeError, ValueError):
        value, limit = 0.0, 0.0
    share = _clamp01((limit - value) / limit) if limit else 0.0
    radius = 40.0
    circumference = 2 * math.pi * radius
    offset = circumference * (1 - share)
    shown = int(value) if float(value).is_integer() else f"{value:g}"
    top = int(limit) if float(limit).is_integer() else f"{limit:g}"
    aria = described or f"{label}: {shown} of {top}"
    return Markup(
        f'<figure class="gauge{" is-empty" if not value else ""}" role="img" aria-label="{escape(aria)}">'
        f'<div class="gauge-dial"><svg viewBox="0 0 100 100" aria-hidden="true">'
        f'<circle class="gauge-track" cx="50" cy="50" r="{radius}"/>'
        f'<circle class="gauge-fill" cx="50" cy="50" r="{radius}" '
        f'stroke-dasharray="{circumference:.2f}" stroke-dashoffset="{offset:.2f}"/></svg>'
        f'<span class="gauge-center"><strong>{shown}</strong><small>of {top}</small></span></div>'
        f'<figcaption><span>{escape(label)}</span>{f"<em>{escape(detail)}</em>" if detail else ""}</figcaption>'
        f'</figure>')


def latency_chart(report: dict, width: int = 560, height: int = 150) -> Markup:
    """Both distributions sorted (an empirical quantile curve), so a shift is visible at a glance."""
    base, soak = sorted(report.get("baseline_ms") or []), sorted(report.get("soak_ms") or [])
    if len(soak) < 2:
        return Markup("")
    ceiling = max((base[int(len(base) * .98)] if base else 0), soak[int(len(soak) * .98)], 1) * 1.15
    grid = "".join(
        f'<line class="grid" x1="0" x2="{width}" y1="{y:.0f}" y2="{y:.0f}"/>'
        f'<text x="4" y="{y - 4:.0f}">{ceiling * share:.0f} ms</text>'
        for share, y in ((s, height - 2 - s * (height - 4)) for s in (0.5, 0.9)))
    paths = []
    for values, css in ((base, "base"), (soak, "soak")):
        if len(values) > 1:
            points = _points(values, width, height, ceiling)
            area = f"0,{height} {points} {width},{height}"
            paths.append(f'<polygon class="area {css}" points="{area}"/>')
            paths.append(f'<polyline class="{css}" pathLength="1" points="{points}"/>')
    return Markup(
        f'<figure class="compare"><div class="legend"><span class="key base">Before the incident</span>'
        f'<span class="key soak">After the fix</span></div>'
        f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="Response times before the incident and after '
        f'the fix, fastest request on the left, slowest on the right">{grid}{"".join(paths)}</svg>'
        f'<div class="axis"><span>fastest requests</span><span>slowest requests</span></div></figure>')


LAYOUT = {"gateway": (86, 78), "orders": (262, 78), "inventory": (438, 32), "redis": (614, 32),
          "postgres": (614, 132), "cloud-canary": (86, 174)}


def topology(snapshot: dict) -> Markup:
    services = snapshot.get("services") or {}
    parts = ['<svg class="map" viewBox="0 0 700 220" role="img" aria-label="Which service calls which">']
    for a, b in snapshot.get("edges") or []:
        if a in LAYOUT and b in LAYOUT:
            (x1, y1), (x2, y2) = LAYOUT[a], LAYOUT[b]
            mid = (x1 + x2) / 2
            parts.append(f'<path class="edge" d="M{x1} {y1} C{mid} {y1}, {mid} {y2}, {x2} {y2}"/>')
    for name, (x, y) in LAYOUT.items():
        info = services.get(name)
        if not info:
            continue
        shown = words.state(info.get("state", "green"))
        healthy = info.get("healthy", 0)
        replicas = info.get("replicas", 0)
        parts.append(
            f'<g class="node tone-{shown["tone"]}" data-service="{escape(name)}">'
            f'<rect x="{x - 70}" y="{y - 24}" width="140" height="48" rx="10"/>'
            f'<circle cx="{x - 54}" cy="{y - 9}" r="4"/>'
            f'<text x="{x - 43}" y="{y - 5}">{escape(name)}</text>'
            f'<text class="sub" x="{x - 43}" y="{y + 13}">{escape(shown["label"])} · '
            f'{healthy}/{replicas}</text></g>')
    return Markup("".join(parts) + "</svg>")

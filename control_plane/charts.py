"""Server-side SVG: metric trends, the baseline-versus-soak chart and the dependency map."""
import json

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


def trend(values: list[float], key: str, service: str = "", width: int = 220, height: int = 36) -> Markup:
    if len(values) < 2:
        return Markup('<span class="muted">collecting data</span>')
    info = words.metric(key, values[-1], service)
    top = _ceiling(key, values, info["limit"])
    line = height - 2 - (info["limit"] / top) * (height - 4)
    shown = json.dumps([words.number(key, v) for v in values])
    label = f"{service} {info['label']}: now {info['value']}, limit {info['limit_text']}"
    return Markup(
        f'<svg class="trend{" over" if info["over"] else ""}" viewBox="0 0 {width} {height}" '
        f'preserveAspectRatio="none" role="img" aria-label="{escape(label)}" data-values="{escape(shown)}">'
        f'<line class="limit" x1="0" x2="{width}" y1="{line:.1f}" y2="{line:.1f}"/>'
        f'<polyline points="{_points(values, width, height, top)}"/>'
        f'<line class="cursor" x1="0" x2="0" y1="0" y2="{height}"/></svg>')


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
    lines = "".join(f'<polyline class="{css}" points="{_points(v, width, height, ceiling)}"/>'
                    for v, css in ((base, "base"), (soak, "soak")) if len(v) > 1)
    return Markup(
        f'<figure class="compare"><div class="legend"><span class="key base">Before the incident</span>'
        f'<span class="key soak">After the fix</span></div>'
        f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="Response times before the incident and after '
        f'the fix, fastest request on the left, slowest on the right">{grid}{lines}</svg>'
        f'<div class="axis"><span>fastest requests</span><span>slowest requests</span></div></figure>')


LAYOUT = {"gateway": (80, 70), "orders": (250, 70), "inventory": (420, 30), "redis": (590, 30),
          "postgres": (590, 120), "cloud-canary": (80, 160)}


def topology(snapshot: dict) -> Markup:
    services = snapshot.get("services") or {}
    parts = ['<svg class="map" viewBox="0 0 670 190" role="img" aria-label="Which service calls which">']
    for a, b in snapshot.get("edges") or []:
        if a in LAYOUT and b in LAYOUT:
            (x1, y1), (x2, y2) = LAYOUT[a], LAYOUT[b]
            parts.append(f'<line class="edge" x1="{x1 + 66}" y1="{y1}" x2="{x2 - 66}" y2="{y2}"/>')
    for name, (x, y) in LAYOUT.items():
        info = services.get(name)
        if not info:
            continue
        code = info.get("state", "green")
        shown = words.state(code)
        parts.append(f'<g class="node tone-{shown["tone"]}"><rect x="{x - 66}" y="{y - 22}" width="132" height="44" '
                     f'rx="8"/><circle cx="{x - 52}" cy="{y - 7}" r="4"/>'
                     f'<text x="{x - 42}" y="{y - 3}">{escape(name)}</text>'
                     f'<text class="sub" x="{x - 42}" y="{y + 13}">{escape(shown["label"])}</text></g>')
    return Markup("".join(parts) + "</svg>")

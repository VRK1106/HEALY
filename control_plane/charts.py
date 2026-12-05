"""Server-side SVG: sparklines, the baseline-versus-soak chart and the dependency map."""
from markupsafe import Markup, escape


def _path(values, width, height, top):
    if len(values) < 2:
        return ""
    step = width / (len(values) - 1)
    return " ".join(f"{i * step:.1f},{height - 2 - (min(v, top) / top) * (height - 4):.1f}"
                    for i, v in enumerate(values))


def sparkline(values: list[float], label: str, width: int = 120, height: int = 28) -> Markup:
    if len(values) < 2:
        return Markup('<span class="muted">no data</span>')
    top = max(values) or 1
    return Markup(f'<svg width="{width}" height="{height}" role="img" aria-label="{escape(label)} trend, '
                  f'latest {values[-1]:.3g}"><polyline fill="none" stroke="currentColor" stroke-width="1.5" '
                  f'points="{_path(values, width, height, top)}"/></svg>')


def latency_chart(report: dict, width: int = 420, height: int = 130) -> Markup:
    """Both distributions sorted (an empirical quantile curve), so a shift is visible at a glance."""
    base, soak = sorted(report.get("baseline_ms") or []), sorted(report.get("soak_ms") or [])
    if len(soak) < 2:
        return Markup('<span class="muted">no soak samples</span>')
    ceiling = max((base[int(len(base) * .98)] if base else 0), soak[int(len(soak) * .98)], 1) * 1.1
    lines = "".join(f'<polyline fill="none" class="{css}" stroke-width="2" points="{_path(v, width, height, ceiling)}"/>'
                    for v, css in ((base, "base"), (soak, "soak")) if len(v) > 1)
    return Markup(f'<figure><svg width="{width}" height="{height}" role="img" aria-label="Latency quantiles, '
                  f'baseline against soak">{lines}</svg><figcaption><span class="key base">baseline</span> '
                  f'<span class="key soak">soak</span> latency by quantile, 0 to {ceiling:.0f} ms</figcaption></figure>')


LAYOUT = {"gateway": (60, 70), "orders": (200, 70), "inventory": (340, 30), "redis": (480, 30),
          "postgres": (480, 110), "cloud-canary": (60, 140)}


def topology(snapshot: dict) -> Markup:
    services = snapshot.get("services") or {}
    parts = ['<svg width="560" height="170" role="img" aria-label="Service dependency map">'
             '<defs><pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
             '<line x1="0" y1="0" x2="0" y2="6" stroke="#b3261e" stroke-width="3"/></pattern></defs>']
    for a, b in snapshot.get("edges") or []:
        if a in LAYOUT and b in LAYOUT:
            (x1, y1), (x2, y2) = LAYOUT[a], LAYOUT[b]
            parts.append(f'<line x1="{x1 + 48}" y1="{y1}" x2="{x2 - 48}" y2="{y2}" stroke="#999"/>')
    for name, (x, y) in LAYOUT.items():
        info = services.get(name)
        if not info:
            continue
        state = escape(info.get("state", "green"))
        parts.append(f'<g><rect x="{x - 48}" y="{y - 16}" width="96" height="32" rx="6" class="node {state}"/>'
                     f'<text x="{x}" y="{y + 4}" text-anchor="middle">{escape(name)}</text>'
                     f'<title>{escape(name)}: {state}</title></g>')
    return Markup("".join(parts) + "</svg>")

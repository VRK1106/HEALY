"""Kayenta-style judgement: statistics against the pre-incident baseline, gated by effect size."""
from statistics import median

from scipy.stats import mannwhitneyu

ALPHA = 0.01
EFFECT = 1.2
MAX_ERROR_RATE = 0.01
MIN_SAMPLES = 20
ABSOLUTE_P95_MS = 300.0
P95_SLACK_MS = 50.0                # a fast baseline makes 1.2x smaller than normal jitter
WORSE_ERROR_STEP = 0.05


def p95(values: list[float]) -> float:
    """Nearest-rank 95th percentile."""
    ordered = sorted(values)
    return ordered[(95 * len(ordered) + 99) // 100 - 1] if ordered else 0.0


def _stats(samples):
    lat = [s[0] for s in samples]
    return {"n": len(samples), "median": round(median(lat), 1) if lat else None,
            "p95": round(p95(lat), 1) if lat else None,
            "error_rate": round(sum(1 for s in samples if s[1]) / len(samples), 4) if samples else None}


def _shift(post, other) -> tuple[float, float]:
    """(one-sided p-value that post is slower, ratio of medians)."""
    a, b = [s[0] for s in post], [s[0] for s in other]
    p = float(mannwhitneyu(a, b, alternative="greater").pvalue)
    return p, float(median(a) / max(median(b), 1e-9))


def judge(baseline: list, pre_action: list, post: list, still_firing=(), slo_ms: float = ABSOLUTE_P95_MS) -> dict:
    """Samples are (latency_ms, is_error). Result is PASS, FAIL or WORSE."""
    report = {"baseline": _stats(baseline), "pre_action": _stats(pre_action), "post": _stats(post),
              "p_value": None, "effect_size": None, "reasons": [],
              "soak_ms": [round(s[0], 1) for s in post][-200:],
              "baseline_ms": [round(s[0], 1) for s in baseline][-200:]}
    reasons = report["reasons"]
    if len(post) < MIN_SAMPLES:
        reasons.append(f"only {len(post)} soak samples, need {MIN_SAMPLES}")
        return {**report, "result": "FAIL"}
    after = report["post"]
    if after["error_rate"] >= MAX_ERROR_RATE:
        reasons.append(f"error rate {after['error_rate']:.1%} is not under {MAX_ERROR_RATE:.0%}")
    if len(baseline) >= MIN_SAMPLES:
        p, ratio = _shift(post, baseline)
        report["p_value"], report["effect_size"] = float(f"{p:.3g}"), round(ratio, 3)
        if p < ALPHA and ratio > EFFECT:
            reasons.append(f"latency still shifted: p={p:.2g}, median {ratio:.2f}x baseline")
        limit = max(EFFECT * report["baseline"]["p95"], report["baseline"]["p95"] + P95_SLACK_MS)
        report["p95_limit_ms"] = round(limit, 1)
        if after["p95"] >= limit:
            reasons.append(f"p95 {after['p95']:.0f} ms is not under the limit of {limit:.0f} ms")
    else:
        report["note"] = "baseline too short, judged against the absolute SLO only"
        if after["p95"] >= slo_ms:
            reasons.append(f"p95 {after['p95']:.0f} ms is not under the {slo_ms:.0f} ms SLO")
    reasons += [f"signal {s} is still over its floor" for s in still_firing]
    if not reasons:
        return {**report, "result": "PASS"}
    if len(pre_action) >= MIN_SAMPLES:
        p, ratio = _shift(post, pre_action)
        slower = p < ALPHA and ratio > EFFECT
        more_errors = after["error_rate"] > report["pre_action"]["error_rate"] + WORSE_ERROR_STEP
        if slower or more_errors:
            reasons.append("worse than just before the action"
                           + (f" (median {ratio:.2f}x)" if slower else " (errors up)"))
            return {**report, "result": "WORSE"}
    return {**report, "result": "FAIL"}

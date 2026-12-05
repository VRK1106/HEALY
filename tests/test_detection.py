import time

import pytest

from conftest import S1, anomaly

from sentinel.collect.logs_drain3 import LogWatcher
from sentinel.collect.probes import classify_cloud, parse_metrics, quantile
from sentinel.correlate.fingerprint import Correlator
from sentinel.correlate.graph import Dependencies
from sentinel.correlate.rank_pagerank import rank
from sentinel.detect.predict_tte import MemoryForecast
from sentinel.detect.robust_z import Detector
from sentinel.detect.severity import severity


def feed(detector, values, signal="latency_p95_ms", start=1000.0):
    return [detector.push("orders", signal, start + 5 * i, v)[0] for i, v in enumerate(values)]


def test_flag_needs_three_persistent_samples():
    d = Detector()
    out = feed(d, [40, 42, 41, 39, 43, 40, 41, 42, 40, 41, 39, 40, 900, 900, 900])
    assert out[-3:] == [False, False, True] and not any(out[:-1])


def test_benign_spike_under_the_floor_never_flags():
    d = Detector()
    assert not any(feed(d, [40, 41, 39, 40, 42, 40, 41, 39, 40, 41, 40, 42] + [140, 180, 200, 190, 170] * 3))


def test_one_off_spike_is_suppressed():
    d = Detector()
    assert not any(feed(d, [40] * 14 + [900, 40, 900, 900, 40]))


def test_anomalous_samples_do_not_become_the_baseline():
    d = Detector()
    assert all(feed(d, [40] * 14 + [900] * 80)[-70:])


def test_lone_resource_signal_is_only_info():
    assert severity({"cpu_pct"}) == "info"
    assert severity({"cpu_pct", "latency_p95_ms"}) == "warning"
    assert severity({"error_rate", "latency_p95_ms"}) == "critical"
    assert severity({"mem_pct", "oom_forecast"}) == "warning"


def test_many_anomalies_become_one_incident_and_info_stays_closed():
    c = Correlator(Dependencies())
    now = time.time()
    found, event = c.add(anomaly("inventory", "cpu_pct")[0], now)
    assert found.phase == "pending" and event == ""
    events = [c.add(anomaly(s, sig, z, v)[0], now + n)[1] for n, (s, sig, z, v) in enumerate(S1)]
    assert "opened" in events and len(c.incidents) == 1                          # clusters joined
    assert next(iter(c.incidents.values())).raw_alerts == 5


def test_unrelated_cloud_alert_is_a_separate_incident():
    c = Correlator(Dependencies())
    a, _ = c.add(anomaly("inventory", "latency_p95_ms")[0])
    b, _ = c.add(anomaly("cloud-canary", "latency_p95_ms")[0])
    assert a.id != b.id


def test_realert_after_resolve_reopens_the_same_incident():
    c = Correlator(Dependencies())
    now = time.time()
    first, _ = c.add(anomaly("orders", "latency_p95_ms")[0], now)
    first.root = "orders"
    c.finish(first, True, now + 10)
    assert c.add(anomaly("orders", "latency_p95_ms")[0], now + 20)[0] is None      # cooldown
    again, event = c.add(anomaly("orders", "latency_p95_ms")[0], now + 120)
    assert again.id == first.id and event == "reopened"


def test_pagerank_blames_the_deep_dependency_not_the_edge_or_the_database():
    anomalies = [anomaly(s, sig, z, v)[0] for s, sig, z, v in S1]
    ranked = rank(anomalies, Dependencies())
    assert ranked[0]["component"] == "inventory" and len(ranked) <= 3


def test_connection_hog_is_the_caller():
    anomalies = [anomaly("gateway", "error_rate", 15)[0], anomaly("orders", "error_rate", 30)[0],
                 anomaly("orders", "log_new_template", 5)[0]]
    assert rank(anomalies, Dependencies())[0]["component"] == "orders"


def test_graph_from_compose_matches_the_demo():
    deps = Dependencies.from_compose("docker-compose.yml")
    assert deps.dependents("inventory") == ["orders"] and deps.dependents("orders") == ["gateway"]


def test_memory_forecast_only_for_steady_growth():
    f = MemoryForecast()
    assert all(f.push("a", 5 * i, 30 + (i % 2)) is None for i in range(12))
    left = [f.push("b", 5 * i, 20 + 3 * i) for i in range(12)][-1]
    assert 60 < left < 120


def test_drain_reports_new_error_template_and_silence_only_after_warmup():
    w = LogWatcher(warmup_s=30)
    for i in range(10):
        assert w.feed("orders", ["INFO orders heartbeat ok service=orders",
                                 f"INFO orders request route=/order status=200 ms={i}"], 1000 + 5 * i) == []
    new = w.feed("orders", ["ERROR orders database connect failed: FATAL: sorry, too many clients already"], 1055)
    assert any(s["signal"] == "log_new_template" and "too many clients" in s["sample"] for s in new)
    assert any(s["signal"] == "log_silence" for s in w.feed("orders", [], 1100))


def test_metrics_quantile_and_cold_start():
    text = ('# TYPE http_requests_total counter\nhttp_requests_total{route="/a",code="200"} 90\n'
            'http_requests_total{route="/a",code="500"} 10\n')
    parsed = parse_metrics(text)
    assert parsed["total"] == 100 and parsed["errors"] == 10
    assert quantile({0.1: 50, 0.5: 100, float("inf"): 100}, 0.95) == pytest.approx(0.46)
    assert classify_cloud(4000, [200, 180]) == "COLD_START"
    assert classify_cloud(4000, [3900, 4100]) == "SLOW"


def test_a_slow_leak_still_crosses_the_memory_floor():
    d, f = Detector(), MemoryForecast()
    flagged = []
    values = [7.0] * 20 + [7 + 3.3 * i for i in range(1, 28)]
    for i, v in enumerate(values):
        ts = 1000 + 5 * i
        growing = f.push("orders", ts, v) is not None
        flagged.append(d.push("orders", "mem_pct", ts, v, frozen=growing)[0])
    assert flagged[-1]

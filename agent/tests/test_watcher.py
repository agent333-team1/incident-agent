"""감시 프로그램(watcher.py) 테스트. 진짜 Prometheus 와 에이전트 서버 없이 정해 둔 응답으로 돈다."""

from datetime import UTC, datetime, timedelta

import watcher

T0 = datetime(2026, 12, 20, 7, 0, tzinfo=UTC)


def prom(values: dict[str, dict[str, float | str]]):
    """QUERIES 키별 {서비스: 값} 을 Prometheus /api/v1/query 응답처럼 돌려주는 fetch."""
    by_query = {watcher.QUERIES[k]: v for k, v in values.items()}

    def fetch(path, params):
        rows = by_query.get(params["query"], {})
        result = [{"metric": {"service_name": svc}, "value": [T0.timestamp(), str(v)]} for svc, v in rows.items()]
        return {"status": "success", "data": {"resultType": "vector", "result": result}}

    return fetch


def make(values, posted=None, fail_post=False, **kw):
    posted = [] if posted is None else posted

    def post(alert):
        if fail_post:
            raise OSError("서버 꺼짐")
        posted.append(alert)

    return watcher.Watcher(prom(values), post, **kw), posted


NORMAL = {"rps": {"payment": 3.0}, "span_error_ratio": {"payment": 0.0}, "span_p95_latency": {"payment": 40}}
BROKEN = {"rps": {"payment": 3.0}, "span_error_ratio": {"payment": 0.07}, "span_p95_latency": {"payment": 40}}


def test_error_ratio_twice_in_a_row_fires_one_alert():
    w, posted = make(BROKEN)
    assert w.check(T0) == []
    alerts = w.check(T0 + timedelta(seconds=30))
    assert len(alerts) == 1 and posted == alerts
    a = alerts[0]
    assert (a.source, a.service, a.rule, a.value) == ("prometheus", "payment", "span_error_ratio", "7.0%")
    assert a.fired_at.tzinfo is not None


def test_once_then_normal_does_not_fire():
    w, posted = make(BROKEN)
    w.check(T0)
    w.fetch = prom(NORMAL)
    assert w.check(T0 + timedelta(seconds=30)) == []
    w.fetch = prom(BROKEN)
    assert w.check(T0 + timedelta(seconds=60)) == []  # 연속이 끊겼으니 다시 1번째


def test_cooldown_blocks_repeat_then_allows_after():
    w, posted = make(BROKEN)
    w.check(T0)
    w.check(T0 + timedelta(seconds=30))
    assert w.check(T0 + timedelta(minutes=5)) == []
    assert len(w.check(T0 + timedelta(minutes=11))) == 1


def test_low_traffic_service_is_ignored():
    w, _ = make({"rps": {"payment": 0.01}, "span_error_ratio": {"payment": 1.0}, "span_p95_latency": {}})
    w.check(T0)
    assert w.check(T0 + timedelta(seconds=30)) == []


def test_payment_level_traffic_is_watched():
    # ser9 실측 payment 초당 0.083
    w, _ = make({"rps": {"payment": 0.083}, "span_error_ratio": {"payment": 0.5}, "span_p95_latency": {}})
    w.check(T0)
    assert len(w.check(T0 + timedelta(seconds=30))) == 1


def test_nan_ratio_is_ignored():
    w, _ = make({"rps": {"payment": 3.0}, "span_error_ratio": {"payment": "NaN"}, "span_p95_latency": {"payment": "NaN"}})
    w.check(T0)
    assert w.check(T0 + timedelta(seconds=30)) == []


def test_prometheus_failure_does_not_raise():
    def broken(path, params):
        raise OSError("연결 거부")

    w = watcher.Watcher(broken, lambda a: None)
    assert w.check(T0) == []


def test_failed_post_is_retried_next_tick():
    w, _ = make(BROKEN, fail_post=True)
    w.check(T0)
    assert w.check(T0 + timedelta(seconds=30)) == []
    posted = []
    w.post = posted.append
    assert len(w.check(T0 + timedelta(seconds=60))) == 1


def test_p95_latency_alert_value_in_ms():
    w, _ = make({"rps": {"cart": 2.0}, "span_error_ratio": {"cart": 0.0}, "span_p95_latency": {"cart": 1830.4}})
    w.check(T0)
    (a,) = w.check(T0 + timedelta(seconds=30))
    assert (a.service, a.rule, a.value) == ("cart", "span_p95_latency", "1830ms")


def test_alert_body_matches_team_contract():
    w, _ = make(BROKEN)
    w.check(T0)
    (a,) = w.check(T0 + timedelta(seconds=30))
    body = watcher.request_body(a)
    assert set(body) == {"alert"}
    assert set(body["alert"]) == {"source", "service", "rule", "value", "fired_at"}
    assert body["alert"]["fired_at"].endswith("Z") or "+" in body["alert"]["fired_at"]


def test_target_url_prefers_proxy(monkeypatch):
    monkeypatch.setenv("AGENT_API_URL", "http://agent:8000/")
    monkeypatch.delenv("ALERT_PROXY_URL", raising=False)
    assert watcher.target_url() == "http://agent:8000/investigate"
    monkeypatch.setenv("ALERT_PROXY_URL", "http://proxy:8010")
    assert watcher.target_url() == "http://proxy:8010/alerts"

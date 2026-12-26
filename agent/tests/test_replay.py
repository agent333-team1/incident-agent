"""녹화 재생(tools/replay.py) 테스트. 녹화 묶음 모양을 본뜬 작은 묶음을 만들어 쓴다. 서비스 이름과 값은 예시다."""

import json
from datetime import UTC, datetime

import pytest

from agents.toolbox import Toolbox
from tools import replay

T0 = datetime(2026, 12, 20, 13, 5, 14, tzinfo=UTC)
NS = 1797772000000000000  # 2026-12-20T13:06:40Z 쯤 (나노초)
CALLS = 'traces_span_metrics_calls_total{service_name="payment"'


def ns(seconds: float) -> str:
    return str(NS + int(seconds * 1e9))


def log(doc_id, service, at, level, number, body):
    return {"_index": "otel-logs-2026-12-20", "_id": doc_id, "@timestamp": at, "body": body,
            "resource": {"service.name": service}, "severity": {"text": level, "number": number}, "attributes": {}}


def span(trace, span_id, service, name, start, end, parent=None, error=None):
    out = {"traceId": trace, "spanId": span_id, "name": name, "kind": 2, "_service": service,
           "startTimeUnixNano": ns(start), "endTimeUnixNano": ns(end), "attributes": [], "status": {}}
    if parent:
        out["parentSpanId"] = parent
    if error is not None:
        out["status"] = {"code": 2, "message": error} if error else {"code": 2}
    return out


FAILED = [span("AAA1", "s1", "checkout", "PlaceOrder", 0, 0.02),
          span("AAA1", "s2", "payment", "charge", 0.005, 0.006, parent="s1", error="Invalid token")]
OK = [span("BBB2", "s3", "checkout", "PlaceOrder", 30, 30.02),
      span("BBB2", "s4", "payment", "charge", 30.005, 30.006, parent="s3")]


@pytest.fixture
def bundle(tmp_path):
    folder = tmp_path / "payment-failure" / "20261220T130246Z"
    folder.mkdir(parents=True)
    files = {
        "alert.json": {"alerts": [{"at": "2026-12-20T13:05:44Z", "service": "payment", "rule": "span_error_ratio"},
                                  {"at": "2026-12-20T13:05:14Z", "service": "checkout", "rule": "span_error_ratio"}]},
        "logs.json": {"hits": [
            log("a1", "payment", "2026-12-20T13:04:00.123456789Z", "warn", 13, "Payment request failed. Invalid token"),
            log("a2", "payment", "2026-12-20T13:05:00Z", "error", 17, "charge timeout"),
            log("a3", "checkout", "2026-12-20T13:05:00Z", "error", 17, "failed to charge card"),
            log("a4", "payment", "2026-12-20T12:00:00Z", "warn", 13, "old warning outside scope"),
        ]},
        "metrics.json": {"services": {
            "payment": [{"t": "2026-12-20T13:04:45Z", "rps": 2.0, "error_ratio": 0.0, "p95_ms": 1.9},
                        {"t": "2026-12-20T13:05:15Z", "rps": 2.0, "error_ratio": 0.5, "p95_ms": 2.1}],
            "checkout": [{"t": "2026-12-20T13:04:45Z", "rps": 0.05, "error_ratio": None, "p95_ms": None},
                         {"t": "2026-12-20T13:05:15Z", "rps": 0.05, "error_ratio": 0.5, "p95_ms": 48.0}],
        }},
        "traces.json": {"services": {
            "payment": {"error_traces": [{"trace_id": "AAA1", "spans_raw": FAILED}],
                        "slowest_traces": [{"trace_id": "BBB2", "spans_raw": OK}]},
            "checkout": {"error_traces": [{"trace_id": "AAA1", "spans_raw": FAILED}], "slowest_traces": []},
        }},
        "answer.json": "이 파일은 재생에서 읽으면 안 된다",  # JSON 이 아니라서 읽으면 테스트가 깨진다
    }
    for name, body in files.items():
        (folder / name).write_text(body if isinstance(body, str) else json.dumps(body), encoding="utf-8")
    return folder


@pytest.fixture
def box(bundle):
    return Toolbox(defaults={"namespace": "otel-demo"}, fetchers=replay.fetchers(bundle))


@pytest.fixture
def scope(bundle):
    return replay.start(bundle)[1]


def test_start_uses_first_alert_and_scope(bundle):
    alert, scope = replay.start(bundle)
    assert (alert.service, alert.rule, alert.fired_at) == ("checkout", "span_error_ratio", T0)
    assert scope.start.isoformat() == "2026-12-20T12:50:14+00:00" and scope.end.isoformat() == "2026-12-20T13:06:14+00:00"


def test_start_without_alerts_is_an_error(bundle):
    (bundle / "alert.json").write_text(json.dumps({"alerts": []}), encoding="utf-8")
    with pytest.raises(ValueError):
        replay.start(bundle)


def test_missing_folder_is_an_error(tmp_path):
    with pytest.raises(FileNotFoundError):
        replay.fetchers(tmp_path / "없음")


# ---- 로그 ----


def test_logs_filter_by_service_time_and_severity(box, scope):
    out = box.execute("get_logs", {"service": "payment"}, scope)
    assert out.status == "ok" and [r.id for r in out.records] == ["log-payment-a1", "log-payment-a2"]  # 오래된 순
    out = box.execute("get_logs", {"service": "payment", "severity": ["error"]}, scope)
    assert [r.raw["doc_id"] for r in out.records] == ["a2"]


def test_logs_keyword_limit_and_first_last_times(box, scope):
    out = box.execute("get_logs", {"service": "payment", "keyword": "invalid TOKEN"}, scope)
    assert [r.raw["doc_id"] for r in out.records] == ["a1"]
    out = box.execute("get_logs", {"service": "payment", "limit": 1}, scope)
    assert [r.raw["doc_id"] for r in out.records] == ["a2"]  # 최신 것부터 자른다
    assert "전체는 2건" in out.summary and "첫 로그는 2026-12-20T13:04:00.123Z" in out.summary


def test_logs_info_level_is_not_recorded(box, scope):
    assert box.execute("get_logs", {"service": "payment", "severity": ["info"]}, scope).status == "empty"


# ---- 지표 ----


@pytest.mark.parametrize("query, kind", [
    (f'sum by (service_name) (rate({CALLS}}}[2m]))', "rps"),
    (f'sum(rate({CALLS},status_code="STATUS_CODE_ERROR"}}[2m]))', "errors_rps"),
    (f'sum(rate({CALLS},status_code="STATUS_CODE_ERROR"}}[2m])) / sum(rate({CALLS}}}[2m]))', "error_ratio"),
    ('histogram_quantile(0.95, sum by (le) (rate(traces_span_metrics_duration_milliseconds_bucket[5m])))', "p95_ms"),
    (f'{CALLS}}}', None),  # rate 가 없는 누적값은 녹화에 없다
    ('kafka_consumer_lag', None),
    ('histogram_quantile(0.99, sum by (le) (rate(traces_span_metrics_duration_milliseconds_bucket[5m])))', None),
])
def test_classify(query, kind):
    assert replay.classify(query) == kind


def test_metric_range_error_ratio(box, scope):
    query = f'sum(rate({CALLS},status_code="STATUS_CODE_ERROR"}}[2m])) / sum(rate({CALLS}}}[2m]))'
    out = box.execute("query_range", {"query": query}, scope)
    assert out.status == "ok" and "처음 0 → 마지막 0.5" in out.summary


def test_metric_instant_picks_point_before_time_and_skips_missing(box, scope):
    query = 'histogram_quantile(0.95, sum by (service_name, le) (rate(traces_span_metrics_duration_milliseconds_bucket{service_name=~"checkout|payment"}[5m])))'
    out = box.execute("query_instant", {"query": query, "at": "2026-12-20T13:05:00Z"}, scope)
    assert out.status == "ok" and [r.raw["labels"] for r in out.records] == [{"service_name": "payment"}]  # checkout 은 값 없음


def test_metric_errors_rps_is_rps_times_ratio(box, scope):
    out = box.execute("query_instant", {"query": f'sum(rate({CALLS},status_code="STATUS_CODE_ERROR"}}[1m]))'}, scope)
    assert out.records[0].raw["value"] == 1.0


def test_metric_not_recorded_or_other_label_filter_is_error(box, scope):
    assert box.execute("query_range", {"query": "kafka_consumer_lag"}, scope).status == "error"
    out = box.execute("query_range", {"query": 'sum(rate(traces_span_metrics_calls_total{span_name="Charge"}[1m]))'}, scope)
    assert out.status == "error" and "span_name" in out.summary


def test_metric_other_grouping_answers_per_service_with_warning(box, scope):
    out = box.execute("query_range", {"query": f'sum by (span_name) (rate({CALLS}}}[1m]))'}, scope)
    assert out.status == "ok" and "서비스별로 답했다" in out.summary


def test_metric_unknown_service_is_empty(box, scope):
    query = 'sum(rate(traces_span_metrics_calls_total{service_name="nope"}[1m]))'
    assert box.execute("query_range", {"query": query}, scope).status == "empty"


# ---- 트레이스 ----


def test_v1_trace_marks_errors_like_jaeger():
    trace = replay.to_v1_trace(FAILED)
    charge = next(sp for sp in trace["spans"] if sp["spanID"] == "s2")
    tags = {t["key"]: t["value"] for t in charge["tags"]}
    assert tags["error"] is True and tags["otel.status_code"] == "ERROR" and tags["otel.status_description"] == "Invalid token"
    assert charge["references"] == [{"refType": "CHILD_OF", "traceID": "aaa1", "spanID": "s1"}]
    assert trace["processes"][charge["processID"]]["serviceName"] == "payment"


def test_search_traces_by_service_errors_and_limit(box, scope):
    wide = {"start": "2026-12-20T13:00:00Z", "end": "2026-12-20T13:10:00Z"}
    out = box.execute("search_traces", {"service": "payment", **wide}, scope)
    assert out.status == "ok" and len(out.records) == 2  # 에러·느린 트레이스 목록에서 겹치는 것은 하나로
    out = box.execute("search_traces", {"service": "payment", "errors_only": True, **wide}, scope)
    assert [r.raw["trace_id"] for r in out.records] == ["aaa1"]
    assert box.execute("search_traces", {"service": "frontend", **wide}, scope).status == "empty"


def test_get_trace_shows_error_message_and_unknown_is_empty(box, scope):
    out = box.execute("get_trace", {"trace_id": "AAA1"}, scope)
    assert out.status == "ok" and "Invalid token" in out.summary
    assert box.execute("get_trace", {"trace_id": "ffff"}, scope).status == "empty"


def test_same_request_gives_same_ids(box, scope):
    first = box.execute("get_trace", {"trace_id": "aaa1"}, scope)
    again = Toolbox(fetchers=box.fetchers).execute("get_trace", {"trace_id": "aaa1"}, scope)
    assert [r.id for r in first.records] == [r.id for r in again.records]


# ---- 쿠버네티스 ----


def test_kubernetes_is_not_recorded(box, scope):
    out = box.execute("get_pod_status", {}, scope)
    assert out.status == "error" and "녹화하지 않아" in out.summary


def test_read_json_prefers_gzip(tmp_path):
    import gzip as gz
    from tools import replay as rp
    (tmp_path / "logs.json.gz").write_bytes(gz.compress(b'{"hits": [1]}'))
    (tmp_path / "alert.json").write_text('{"alerts": []}', encoding="utf-8")
    assert rp.read_json(tmp_path / "logs.json") == {"hits": [1]}
    assert rp.read_json(tmp_path / "alert.json") == {"alerts": []}

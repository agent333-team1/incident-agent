"""Prometheus 조회 도구 테스트. 실행: agent/ 에서  .venv/bin/python -m unittest tests.test_prometheus -v

- 응답 샘플은 Prometheus 공식 HTTP API 문서의 형식을 따라 직접 만든 것이다. 실제 서버의 응답이 아니다.
  (지표 이름 http_requests_total, demo_metric 등도 모두 예시이며 실제 서버에 있다는 뜻이 아니다)
- 서버 문제 테스트는 내 컴퓨터 안의 가짜 서버(127.0.0.1)로 실제 HTTP 코드를 거치게 한다.
"""

import json
import socket
import threading
import unittest
from datetime import UTC, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from urllib.parse import parse_qs, urlparse

import schemas as s
from tools import prometheus

T0 = datetime(2026, 12, 18, 22, 15, 0, tzinfo=UTC)
T1 = T0 + timedelta(minutes=5)
TS0 = T0.timestamp()


def ok(result_type, result, **extra):
    return {"status": "success", "data": {"resultType": result_type, "result": result}, **extra}


VECTOR = ok("vector", [
    {"metric": {"__name__": "http_requests_total", "service": "payment"}, "value": [TS0, "12"]},
    {"metric": {"__name__": "http_requests_total", "service": "cart"}, "value": [TS0, "NaN"]},
])
MATRIX_ONE = ok("matrix", [{
    "metric": {"__name__": "demo_metric", "service": "payment"},
    "values": [[TS0 + 60 * i, str(v)] for i, v in enumerate([1, 2, "NaN", 4.5, 3])],
}])
EMPTY = ok("vector", [])


def serve(response):
    return lambda path, params: response


class RequestTests(unittest.TestCase):
    def test_instant_request(self):
        path, params = prometheus.instant_request(" up ", T0)
        self.assertEqual((path, params), ("/api/v1/query", {"query": "up", "time": "2026-12-18T22:15:00.000Z"}))
        self.assertEqual(prometheus.instant_request("up", None)[1], {"query": "up"})  # time 없음 = 서버의 지금

    def test_range_request_is_utc_and_deterministic(self):
        kst = timezone(timedelta(hours=9))
        a = prometheus.range_request("up", T0.astimezone(kst), T1.astimezone(kst), timedelta(seconds=15))
        b = prometheus.range_request("up", T0, T1, 15)
        self.assertEqual(a, b)
        self.assertEqual(a, ("/api/v1/query_range", {
            "query": "up", "start": "2026-12-18T22:15:00.000Z", "end": "2026-12-18T22:20:00.000Z", "step": "15"}))
        self.assertEqual(prometheus.range_request("up", T0, T1, 7.5)[1]["step"], "7.5")

    def test_bad_input_is_value_error(self):
        for bad in (lambda: prometheus.instant_request("  ", T0), lambda: prometheus.instant_request("x" * 3000, T0),
                    lambda: prometheus.instant_request("up", datetime(2026, 12, 18, 22, 0)),
                    lambda: prometheus.range_request("up", T1, T0, 15), lambda: prometheus.range_request("up", T0, T0, 15),
                    lambda: prometheus.range_request("up", T0, T1, 0), lambda: prometheus.range_request("up", T0, T1, -5),
                    lambda: prometheus.range_request("up", T0, T0 + timedelta(hours=1), 1)):  # 3601점 > 500
            with self.assertRaises(ValueError):
                bad()

    def test_point_limit_boundary(self):
        prometheus.range_request("up", T0, T0 + timedelta(seconds=499), 1)  # 500점: 허용
        with self.assertRaises(ValueError):
            prometheus.range_request("up", T0, T0 + timedelta(seconds=500), 1)  # 501점


class InstantTests(unittest.TestCase):
    def test_vector_becomes_records(self):
        out = prometheus.query_instant("http_requests_total", T0, fetch=serve(VECTOR))
        self.assertEqual((out.status, out.error_kind, len(out.records)), ("ok", None, 2))
        first = out.records[0]
        self.assertIsInstance(first, s.Record)
        s.Record.model_validate(first.model_dump())  # schemas.py 규격에 맞는다
        self.assertEqual(first.source, "prometheus")
        self.assertEqual(first.at, T0)
        self.assertEqual(first.summary, 'http_requests_total{service="payment"} = 12')
        self.assertEqual(first.raw["value"], 12.0)
        self.assertEqual(first.raw["labels"], {"__name__": "http_requests_total", "service": "payment"})
        self.assertRegex(first.id, r"^metric-http-requests-total-2215-[0-9a-f]{6}$")
        self.assertIsNone(out.chart)
        self.assertIn("시계열 2개", out.summary)

    def test_nan_is_kept_as_text(self):
        record = prometheus.query_instant("x", T0, fetch=serve(VECTOR)).records[1]
        self.assertIsNone(record.raw["value"])
        self.assertEqual(record.raw["value_text"], "NaN")
        record.model_dump_json()  # 직렬화 가능

    def test_scalar_result(self):
        out = prometheus.query_instant("1+1", T0, fetch=serve(ok("scalar", [TS0, "2"])))
        self.assertEqual((out.status, len(out.records), out.records[0].raw["value"]), ("ok", 1, 2.0))
        self.assertRegex(out.records[0].id, r"^metric-query-2215-")  # __name__ 이 없으면 query

    def test_ids_are_stable_and_distinct(self):
        a = prometheus.query_instant("up", T0, fetch=serve(VECTOR))
        b = prometheus.query_instant("up", T0, fetch=serve(VECTOR))
        c = prometheus.query_instant("other", T0, fetch=serve(VECTOR))
        self.assertEqual([r.id for r in a.records], [r.id for r in b.records])
        self.assertEqual(len({r.id for r in a.records}), 2)  # 라벨이 다르면 id 도 다르다
        self.assertNotEqual(a.records[0].id, c.records[0].id)

    def test_empty_is_not_error(self):
        out = prometheus.query_instant("nope", T0, fetch=serve(EMPTY))
        self.assertEqual((out.status, out.error_kind, out.records), ("empty", None, []))
        self.assertIn("확인하지 못", out.summary)

    def test_series_limit(self):
        many = ok("vector", [{"metric": {"__name__": "m", "i": str(i)}, "value": [TS0, "1"]} for i in range(80)])
        out = prometheus.query_instant("m", T0, fetch=serve(many))
        self.assertEqual(len(out.records), prometheus.MAX_SERIES)
        self.assertIn("시계열 80개", out.summary)
        self.assertIn(f"상위 {prometheus.MAX_SERIES}개만", out.summary)

    def test_warnings_are_reported(self):
        out = prometheus.query_instant("up", T0, fetch=serve({**VECTOR, "warnings": ["some warning"]}))
        self.assertIn("some warning", out.summary)

    def test_unsupported_and_broken_responses_are_errors(self):
        cases = [
            ok("matrix", []), ok("string", [TS0, "x"]),
            {"status": "error", "errorType": "bad_data", "error": "parse error"},
            {"status": "success"}, {"status": "success", "data": {"resultType": "vector"}},
            ok("vector", "x"), ok("vector", [{"metric": {}, "value": "x"}]),
            ok("vector", [{"metric": {}, "value": ["t", "1"]}]), ok("vector", [{"metric": {}, "value": [1e30, "1"]}]), {},
        ]
        for response in cases:
            out = prometheus.query_instant("up", T0, fetch=serve(response))
            self.assertEqual((out.status, out.error_kind), ("error", "response"), response)

    def test_fetch_exception_is_error(self):
        def boom(path, params):
            raise prometheus.QueryError("connection", "끊김")

        out = prometheus.query_instant("up", T0, fetch=boom)
        self.assertEqual((out.status, out.error_kind), ("error", "connection"))
        self.assertIn("알 수 없다", out.summary)


class RangeTests(unittest.TestCase):
    def test_matrix_becomes_record_with_stats(self):
        out = prometheus.query_range("demo_metric", T0, T1, 60, fetch=serve(MATRIX_ONE))
        self.assertEqual((out.status, len(out.records)), ("ok", 1))
        record = out.records[0]
        s.Record.model_validate(record.model_dump())
        self.assertEqual(record.at, T0 + timedelta(minutes=4))  # 마지막 점의 시각
        self.assertEqual(record.raw["stats"], {"first": 1.0, "last": 3.0, "min": 1.0, "max": 4.5, "avg": 2.625})
        self.assertEqual(len(record.raw["points"]), 5)
        self.assertEqual(record.raw["points"][2], ["2026-12-18T22:17:00.000Z", None, "NaN"])  # NaN 은 None + 원문
        self.assertIn("5점", record.summary)
        self.assertIn("최대 4.5", record.summary)
        self.assertEqual(record.raw["step_seconds"], 60.0)
        record.model_dump_json()

    def test_single_series_has_spark_chart_without_nan(self):
        chart = prometheus.query_range("demo_metric", T0, T1, 60, fetch=serve(MATRIX_ONE)).chart
        self.assertIsInstance(chart, s.SparkChart)
        self.assertEqual(chart.points, [1.0, 2.0, 4.5, 3.0])
        self.assertIn("demo_metric", chart.label)

    def test_multiple_series_have_no_chart(self):
        two = ok("matrix", MATRIX_ONE["data"]["result"] * 2)
        two["data"]["result"][1] = {**two["data"]["result"][1], "metric": {"__name__": "demo_metric", "service": "cart"}}
        out = prometheus.query_range("demo_metric", T0, T1, 60, fetch=serve(two))
        self.assertEqual((len(out.records), out.chart), (2, None))

    def test_all_nan_series(self):
        nan = ok("matrix", [{"metric": {}, "values": [[TS0, "NaN"], [TS0 + 60, "+Inf"]]}])
        out = prometheus.query_range("x", T0, T1, 60, fetch=serve(nan))
        self.assertEqual((out.status, out.records[0].raw["stats"], out.chart), ("ok", {}, None))
        self.assertIn("숫자가 아닌", out.records[0].summary)

    def test_ids_are_stable_and_depend_on_range(self):
        a = prometheus.query_range("demo_metric", T0, T1, 60, fetch=serve(MATRIX_ONE)).records[0].id
        b = prometheus.query_range("demo_metric", T0, T1, 60, fetch=serve(MATRIX_ONE)).records[0].id
        c = prometheus.query_range("demo_metric", T0, T1 + timedelta(minutes=1), 60, fetch=serve(MATRIX_ONE)).records[0].id
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_empty_and_errors(self):
        self.assertEqual(prometheus.query_range("x", T0, T1, 60, fetch=serve(ok("matrix", []))).status, "empty")
        for response in (ok("vector", []), ok("matrix", [{"metric": {}}]), ok("matrix", [{"metric": {}, "values": []}])):
            out = prometheus.query_range("x", T0, T1, 60, fetch=serve(response))
            self.assertEqual((out.status, out.error_kind), ("error", "response"), response)

    def test_replay_style_fetch_sees_deterministic_requests(self):
        """녹화 재생용 fetch 가 같은 입력에서 항상 같은 (경로, 파라미터)를 받는지. 녹화 파일 모양은 정하지 않았다."""
        seen = []

        def replay(path, params):
            seen.append((path, tuple(sorted(params.items()))))
            return MATRIX_ONE

        for _ in range(2):
            prometheus.query_range("demo_metric", T0, T1, 60, fetch=replay)
        self.assertEqual(len(seen), 2)
        self.assertEqual(seen[0], seen[1])


class FakeServer(BaseHTTPRequestHandler):
    """내 컴퓨터 안의 가짜 Prometheus. 받은 요청을 기록하고 정해 둔 답을 보낸다."""

    reply = (200, b"{}")
    seen: list[dict] = []

    def do_GET(self):
        url = urlparse(self.path)
        FakeServer.seen.append({"path": url.path, "params": {k: v[0] for k, v in parse_qs(url.query).items()},
                                "auth": self.headers.get("Authorization")})
        status, payload = FakeServer.reply
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeServer)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        FakeServer.seen = []
        env = {"PROMETHEUS_URL": self.url + "/proxy/", "NO_PROXY": "127.0.0.1", "PROMETHEUS_TIMEOUT": "3"}
        patcher = mock.patch.dict("os.environ", env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def reply(self, status, body):
        FakeServer.reply = (status, body if isinstance(body, bytes) else json.dumps(body).encode())

    def test_real_http_instant_request_shape(self):
        self.reply(200, VECTOR)
        out = prometheus.query_instant("up", T0)
        self.assertEqual(out.status, "ok")
        sent = FakeServer.seen[0]
        self.assertEqual((sent["path"], sent["params"]), ("/proxy/api/v1/query", {"query": "up", "time": "2026-12-18T22:15:00.000Z"}))
        self.assertIsNone(sent["auth"])

    def test_real_http_range_request_shape(self):
        self.reply(200, MATRIX_ONE)
        prometheus.query_range("rate(x[1m])", T0, T1, timedelta(seconds=60))
        sent = FakeServer.seen[0]
        self.assertEqual(sent["path"], "/proxy/api/v1/query_range")
        self.assertEqual(sent["params"], {"query": "rate(x[1m])", "start": "2026-12-18T22:15:00.000Z",
                                          "end": "2026-12-18T22:20:00.000Z", "step": "60"})

    def test_basic_and_token_auth(self):
        self.reply(200, VECTOR)
        with mock.patch.dict("os.environ", {"PROMETHEUS_USER": "reader", "PROMETHEUS_PASSWORD": "pw"}):
            prometheus.query_instant("up", T0)
        with mock.patch.dict("os.environ", {"PROMETHEUS_TOKEN": "tok123"}):
            prometheus.query_instant("up", T0)
        self.assertEqual(FakeServer.seen[0]["auth"], "Basic cmVhZGVyOnB3")
        self.assertEqual(FakeServer.seen[1]["auth"], "Bearer tok123")

    def test_http_errors_are_error_not_empty(self):
        cases = [
            (400, {"status": "error", "errorType": "bad_data", "error": "invalid parameter query"}, "bad_data"),
            (422, {"status": "error", "errorType": "execution", "error": "expanding series"}, "execution"),
            (503, {"kind": "Status", "message": 'no endpoints available for service "prometheus"'}, "no endpoints"),
            (401, b"<html>401 Authorization Required</html>", "401"),
        ]
        for status, body, expect in cases:
            self.reply(status, body)
            out = prometheus.query_instant("up", T0)
            self.assertEqual((out.status, out.error_kind), ("error", "http"), status)
            self.assertIn(expect, out.summary)
            self.assertIn(str(status), out.summary)

    def test_html_page_is_response_error(self):
        self.reply(200, b"<html>login</html>")
        self.assertEqual(prometheus.query_instant("up", T0).error_kind, "response")

    def test_connection_refused(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        with mock.patch.dict("os.environ", {"PROMETHEUS_URL": f"http://127.0.0.1:{port}"}):
            out = prometheus.query_instant("up", T0)
        self.assertEqual((out.status, out.error_kind), ("error", "connection"))

    def test_empty_vs_error_are_distinguishable(self):
        self.reply(200, EMPTY)
        empty = prometheus.query_instant("up", T0)
        self.reply(503, {"message": "down"})
        failed = prometheus.query_instant("up", T0)
        self.assertNotEqual((empty.status, empty.summary), (failed.status, failed.summary))

    def test_missing_or_bad_config(self):
        for env in ({}, {"PROMETHEUS_URL": "ftp://x"}, {"PROMETHEUS_URL": self.url, "PROMETHEUS_TIMEOUT": "abc"}):
            with mock.patch.dict("os.environ", env, clear=True):
                out = prometheus.query_instant("up", T0)
            self.assertEqual((out.status, out.error_kind), ("error", "config"), env)

    def test_secrets_not_in_repr(self):
        config = prometheus.Config(url="http://x", user="u", password="secret", token="tok")
        self.assertNotIn("secret", repr(config))
        self.assertNotIn("tok", repr(config))


if __name__ == "__main__":
    unittest.main()

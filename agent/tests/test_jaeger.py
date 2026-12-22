"""Jaeger 트레이스 조회 도구 테스트. 실행: agent/ 에서  .venv/bin/python -m unittest tests.test_jaeger -v

- 응답 샘플은 Jaeger UI 가 쓰는 JSON API 형식을 따라 직접 만든 것이다. 실제 서버의 응답이 아니다.
  (서비스 이름 frontend, checkout, payment 와 Trace ID 는 모두 예시이며 실제 서버에 있다는 뜻이 아니다)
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
from tools import jaeger

T0 = datetime(2026, 12, 18, 22, 15, 0, tzinfo=UTC)
T1 = T0 + timedelta(minutes=5)
US0 = int((T0 - jaeger.EPOCH) / timedelta(microseconds=1))
TID = "5b8efff798038103d269b633813fc60c"
TID2 = "00000000000000aa"
PROCESSES = {"p1": {"serviceName": "frontend", "tags": []}, "p2": {"serviceName": "checkout", "tags": []},
             "p3": {"serviceName": "payment", "tags": []}}


def span(span_id, op, process, offset_ms, dur_ms, parent=None, tags=None, trace_id=TID):
    return {
        "traceID": trace_id, "spanID": span_id, "operationName": op, "processID": process,
        "startTime": US0 + offset_ms * 1000, "duration": dur_ms * 1000, "logs": [], "warnings": None,
        "references": [{"refType": "CHILD_OF", "traceID": trace_id, "spanID": parent}] if parent else [],
        "tags": [{"key": k, "type": "string", "value": v} for k, v in (tags or {}).items()],
    }


def trace(trace_id=TID, failing=True):
    err = {"error": True, "otel.status_description": "card declined"} if failing else {}
    return {"traceID": trace_id, "processes": PROCESSES, "warnings": None, "spans": [
        span("c3", "POST /charge", "p3", 30, 40, parent="b2", tags=err, trace_id=trace_id),
        span("a1", "GET /checkout", "p1", 0, 100, trace_id=trace_id),  # 일부러 순서를 섞는다
        span("b2", "PlaceOrder", "p2", 10, 80, parent="a1", tags=err, trace_id=trace_id),
    ]}


def reply(*traces):
    return {"data": list(traces), "total": 0, "limit": 0, "offset": 0, "errors": None}


def serve(response):
    return lambda path, params: response


class RequestTests(unittest.TestCase):
    def test_search_request(self):
        path, params = jaeger.search_request(" frontend ", T0, T1, 5)
        self.assertEqual(path, "/api/traces")
        self.assertEqual(params, {"service": "frontend", "start": str(US0), "end": str(US0 + 300_000_000), "limit": "5"})

    def test_search_request_is_utc_and_deterministic(self):
        kst = timezone(timedelta(hours=9))
        a = jaeger.search_request("frontend", T0.astimezone(kst), T1.astimezone(kst), 5, True)
        b = jaeger.search_request("frontend", T0, T1, 5, True)
        self.assertEqual(a, b)
        self.assertEqual(a[1]["tags"], '{"error":"true"}')

    def test_limit_is_clamped(self):
        self.assertEqual(jaeger.search_request("f", T0, T1, 0)[1]["limit"], "1")
        self.assertEqual(jaeger.search_request("f", T0, T1, 9999)[1]["limit"], str(jaeger.MAX_TRACES))

    def test_trace_request(self):
        self.assertEqual(jaeger.trace_request(f" {TID.upper()} "), (f"/api/traces/{TID}", {}))

    def test_bad_input_is_value_error(self):
        for bad in (lambda: jaeger.search_request(" ", T0, T1), lambda: jaeger.search_request("f", T1, T0),
                    lambda: jaeger.search_request("f", T0, T0), lambda: jaeger.search_request("f", datetime(2026, 1, 1), T1),
                    lambda: jaeger.trace_request(""), lambda: jaeger.trace_request("../admin"),
                    lambda: jaeger.trace_request("xyz"), lambda: jaeger.trace_request("a" * 33)):
            with self.assertRaises(ValueError):
                bad()


class SearchTests(unittest.TestCase):
    def test_search_result_becomes_records(self):
        out = jaeger.search_traces("frontend", T0, T1, fetch=serve(reply(trace(), trace(TID2, failing=False))))
        self.assertEqual((out.status, out.error_kind, len(out.records)), ("ok", None, 2))
        record = out.records[0]
        self.assertIsInstance(record, s.Record)
        s.Record.model_validate(record.model_dump())  # schemas.py 규격에 맞는다
        self.assertEqual(record.source, "jaeger")
        self.assertEqual(record.id, f"trace-frontend-{TID}")
        self.assertEqual(record.at, T0)
        self.assertEqual(record.raw["root_service"], "frontend")  # 순서가 섞여 있어도 부모 없는 span 이 루트
        self.assertEqual(record.raw["root_operation"], "GET /checkout")
        self.assertEqual(record.raw["span_count"], 3)
        self.assertEqual(record.raw["duration_ms"], 100.0)
        self.assertEqual(record.raw["services"], {"frontend": 1, "checkout": 1, "payment": 1})
        self.assertEqual(record.raw["error_services"], {"checkout": 1, "payment": 1})
        self.assertIn("오류 span checkout 1, payment 1", record.summary)
        self.assertIn("오류 span 없음", out.records[1].summary)
        self.assertIn("오류 있는 트레이스 1건", out.summary)
        record.model_dump_json()

    def test_records_are_oldest_first_and_ids_stable(self):
        late = trace(TID2, failing=False)
        for sp in late["spans"]:
            sp["startTime"] += 60_000_000
        a = jaeger.search_traces("frontend", T0, T1, fetch=serve(reply(late, trace())))
        b = jaeger.search_traces("frontend", T0, T1, fetch=serve(reply(trace(), late)))
        self.assertEqual([r.id for r in a.records], [r.id for r in b.records])
        self.assertEqual([r.raw["trace_id"] for r in a.records], [TID, TID2])

    def test_empty_is_not_error(self):
        out = jaeger.search_traces("frontend", T0, T1, fetch=serve(reply()))
        self.assertEqual((out.status, out.error_kind, out.records), ("empty", None, []))
        self.assertIn("확인하지 못", out.summary)

    def test_broken_responses_are_errors(self):
        cases = [{}, {"data": None}, {"data": "x"}, {"data": [], "errors": [{"code": 400, "msg": "bad request"}]},
                 reply({"traceID": "a"}), reply({"traceID": "a", "spans": []}), reply({"traceID": "a", "spans": [{}], "processes": {}}),
                 reply("x"), reply({**trace(), "spans": [{**trace()["spans"][0], "startTime": "abc"}]})]
        for response in cases:
            out = jaeger.search_traces("frontend", T0, T1, fetch=serve(response))
            self.assertEqual((out.status, out.error_kind), ("error", "response"), response)

    def test_fetch_exception_is_error(self):
        def boom(path, params):
            raise jaeger.QueryError("connection", "끊김")

        out = jaeger.search_traces("frontend", T0, T1, fetch=boom)
        self.assertEqual((out.status, out.error_kind), ("error", "connection"))
        self.assertIn("알 수 없다", out.summary)

    def test_unknown_service_process_and_cycle_do_not_crash(self):
        odd = trace()
        for sp in odd["spans"]:
            sp["processID"] = "missing"
        out = jaeger.search_traces("frontend", T0, T1, fetch=serve(reply(odd)))
        self.assertEqual(out.records[0].raw["services"], {"unknown": 3})

    def test_limit_note(self):
        out = jaeger.search_traces("frontend", T0, T1, limit=1, fetch=serve(reply(trace())))
        self.assertIn("최대 1건까지만", out.summary)


class GetTraceTests(unittest.TestCase):
    def test_detail_has_trace_and_error_span_records(self):
        out = jaeger.get_trace(TID, fetch=serve(reply(trace())))
        self.assertEqual((out.status, len(out.records)), ("ok", 3))
        head, *spans = out.records
        self.assertEqual(head.id, f"trace-frontend-{TID}")  # 검색으로 본 Record 와 같은 id
        self.assertEqual(head.id, jaeger.search_traces("frontend", T0, T1, fetch=serve(reply(trace()))).records[0].id)
        self.assertEqual([x["span_id"] for x in head.raw["spans"]], ["a1", "b2", "c3"])  # 시작 시각 순
        self.assertEqual(head.raw["spans"][2]["parent_span_id"], "b2")
        self.assertEqual(head.raw["spans"][2]["start_offset_ms"], 30.0)
        self.assertEqual(head.raw["spans_truncated"], 0)
        self.assertEqual({r.id for r in spans}, {f"span-checkout-{TID}-b2", f"span-payment-{TID}-c3"})
        for r in spans:
            s.Record.model_validate(r.model_dump())
        payment = next(r for r in spans if r.raw["service"] == "payment")
        self.assertEqual(payment.at, T0 + timedelta(milliseconds=30))
        self.assertEqual(payment.raw["error_message"], "card declined")
        self.assertIn("payment POST /charge 오류", payment.summary)
        self.assertIn("card declined", out.summary)

    def test_trace_without_errors_has_only_trace_record(self):
        out = jaeger.get_trace(TID, fetch=serve(reply(trace(failing=False))))
        self.assertEqual(len(out.records), 1)
        self.assertIn("오류 span 없음", out.summary)

    def test_otel_status_code_marks_error(self):
        t = trace(failing=False)
        t["spans"][0]["tags"] = [{"key": "otel.status_code", "type": "string", "value": "ERROR"}]
        self.assertEqual(len(jaeger.get_trace(TID, fetch=serve(reply(t))).records), 2)

    def test_span_limits(self):
        many = {"traceID": TID, "processes": PROCESSES, "spans": [
            span(f"s{i:03d}", "op", "p2", i, 1, parent="s000" if i else None, tags={"error": True}) for i in range(150)]}
        out = jaeger.get_trace(TID, fetch=serve(reply(many)))
        self.assertEqual(len(out.records), 1 + jaeger.MAX_ERROR_SPANS)
        self.assertEqual(len(out.records[0].raw["spans"]), jaeger.MAX_SPANS)
        self.assertEqual(out.records[0].raw["spans_truncated"], 50)
        self.assertIn("외 147개", out.summary)

    def test_tag_values_are_trimmed(self):
        t = trace()
        t["spans"][0]["tags"].append({"key": "note", "type": "string", "value": "x\n" * 500})
        record = jaeger.get_trace(TID, fetch=serve(reply(t))).records[1]
        self.assertTrue(all(len(v) <= 200 and "\n" not in v for v in record.raw["tags"].values()))

    def test_not_found_is_empty(self):
        def missing(path, params):
            raise jaeger.TraceNotFound

        for fetch in (missing, serve(reply())):
            out = jaeger.get_trace(TID, fetch=fetch)
            self.assertEqual((out.status, out.error_kind, out.records), ("empty", None, []))

    def test_broken_response_is_error(self):
        out = jaeger.get_trace(TID, fetch=serve({"data": [{"traceID": TID}]}))
        self.assertEqual((out.status, out.error_kind), ("error", "response"))


class FakeServer(BaseHTTPRequestHandler):
    """내 컴퓨터 안의 가짜 Jaeger. 받은 요청을 기록하고 정해 둔 답을 보낸다."""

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
        env = {"JAEGER_URL": self.url + "/proxy/", "NO_PROXY": "127.0.0.1", "JAEGER_TIMEOUT": "3"}
        patcher = mock.patch.dict("os.environ", env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def reply(self, status, body):
        FakeServer.reply = (status, body if isinstance(body, bytes) else json.dumps(body).encode())

    def test_real_http_search_request_shape(self):
        self.reply(200, reply(trace()))
        out = jaeger.search_traces("frontend", T0, T1, 5, True)
        self.assertEqual(out.status, "ok")
        sent = FakeServer.seen[0]
        self.assertEqual(sent["path"], "/proxy/api/traces")
        self.assertEqual(sent["params"], {"service": "frontend", "start": str(US0), "end": str(US0 + 300_000_000),
                                          "limit": "5", "tags": '{"error":"true"}'})
        self.assertIsNone(sent["auth"])

    def test_real_http_trace_request_shape(self):
        self.reply(200, reply(trace()))
        self.assertEqual(jaeger.get_trace(TID).status, "ok")
        self.assertEqual(FakeServer.seen[0]["path"], f"/proxy/api/traces/{TID}")
        self.assertEqual(FakeServer.seen[0]["params"], {})

    def test_basic_and_token_auth(self):
        self.reply(200, reply(trace()))
        with mock.patch.dict("os.environ", {"JAEGER_USER": "reader", "JAEGER_PASSWORD": "pw"}):
            jaeger.get_trace(TID)
        with mock.patch.dict("os.environ", {"JAEGER_TOKEN": "tok123"}):
            jaeger.get_trace(TID)
        self.assertEqual(FakeServer.seen[0]["auth"], "Basic cmVhZGVyOnB3")
        self.assertEqual(FakeServer.seen[1]["auth"], "Bearer tok123")

    def test_trace_not_found_404_is_empty(self):
        self.reply(404, {"data": None, "errors": [{"code": 404, "msg": "trace not found"}]})
        out = jaeger.get_trace(TID)
        self.assertEqual((out.status, out.error_kind), ("empty", None))

    def test_other_404_is_error_not_empty(self):
        """프록시 경로가 틀려서 생긴 404 를 "트레이스 없음"으로 착각하면 안 된다."""
        self.reply(404, {"kind": "Status", "message": "the server could not find the requested resource"})
        self.assertEqual((jaeger.get_trace(TID).status, jaeger.get_trace(TID).error_kind), ("error", "http"))
        self.assertEqual(jaeger.search_traces("frontend", T0, T1).error_kind, "http")
        self.reply(404, b"<html>404 page not found</html>")
        self.assertEqual(jaeger.get_trace(TID).error_kind, "http")

    def test_http_errors_are_error_not_empty(self):
        cases = [
            (400, {"data": None, "errors": [{"code": 400, "msg": "parameter 'service' is required"}]}, "service"),
            (500, {"data": None, "errors": [{"code": 500, "msg": "storage unavailable"}]}, "storage unavailable"),
            (503, {"kind": "Status", "message": 'no endpoints available for service "jaeger"'}, "no endpoints"),
            (401, b"<html>401 Authorization Required</html>", "401"),
        ]
        for status, body, expect in cases:
            self.reply(status, body)
            out = jaeger.search_traces("frontend", T0, T1)
            self.assertEqual((out.status, out.error_kind), ("error", "http"), status)
            self.assertIn(expect, out.summary)
            self.assertIn(str(status), out.summary)

    def test_html_page_is_response_error(self):
        self.reply(200, b"<html>login</html>")
        self.assertEqual(jaeger.search_traces("frontend", T0, T1).error_kind, "response")

    def test_connection_refused(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        with mock.patch.dict("os.environ", {"JAEGER_URL": f"http://127.0.0.1:{port}"}):
            out = jaeger.search_traces("frontend", T0, T1)
        self.assertEqual((out.status, out.error_kind), ("error", "connection"))

    def test_empty_vs_error_are_distinguishable(self):
        self.reply(200, reply())
        empty = jaeger.search_traces("frontend", T0, T1)
        self.reply(503, {"message": "down"})
        failed = jaeger.search_traces("frontend", T0, T1)
        self.assertNotEqual((empty.status, empty.summary), (failed.status, failed.summary))

    def test_missing_or_bad_config(self):
        for env in ({}, {"JAEGER_URL": "ftp://x"}, {"JAEGER_URL": self.url, "JAEGER_TIMEOUT": "abc"}):
            with mock.patch.dict("os.environ", env, clear=True):
                out = jaeger.search_traces("frontend", T0, T1)
            self.assertEqual((out.status, out.error_kind), ("error", "config"), env)

    def test_secrets_not_in_repr(self):
        config = jaeger.Config(url="http://x", user="u", password="secret", token="tok")
        self.assertNotIn("secret", repr(config))
        self.assertNotIn("tok", repr(config))


class ReplayStyleTests(unittest.TestCase):
    def test_replay_style_fetch_sees_deterministic_requests(self):
        """녹화 재생용 fetch 가 같은 입력에서 항상 같은 (경로, 파라미터)를 받는지. 녹화 파일 모양은 정하지 않았다."""
        seen = []

        def replay(path, params):
            seen.append((path, tuple(sorted(params.items()))))
            return reply(trace())

        for _ in range(2):
            jaeger.search_traces("frontend", T0, T1, 5, True, fetch=replay)
            jaeger.get_trace(TID, fetch=replay)
        self.assertEqual(seen[0], seen[2])
        self.assertEqual(seen[1], seen[3])


if __name__ == "__main__":
    unittest.main()

"""인프라 담당 AI 테스트. 실행: agent/ 에서  .venv/bin/python -m unittest tests.test_infra -v

진짜 AI 대신 정해 둔 차례로 답하는 가짜 AI 를, 진짜 서버 대신 가짜 Prometheus·쿠버네티스 응답을 쓴다.
응답 모양(지표 이름, 라벨)은 2026-12-22 팀 장비에서 본 것을 따라 만든 예시이며 실제 장애 데이터가 아니다.
"""

import asyncio
import json
import os
import re
import unittest
from datetime import UTC, datetime, timedelta
from unittest import mock

import fake
import schemas as s
from agents import infra
from agents.dependency import FinalReport, ToolRequest
from agents.infra_tools import InfraTools, pod_pattern
from agents.toolbox import ToolArgError

T0 = datetime(2026, 12, 22, 5, 0, tzinfo=UTC)
FIRED = T0 + timedelta(minutes=10)
END = T0 + timedelta(minutes=15)
SCOPE = s.Scope(start=T0, end=END, targets=["checkout"])
ALERT = s.Alert(source="manual", service="checkout", rule="manual", value="장애 UI 조사 요청", fired_at=FIRED)
MI = 1024 * 1024


def series(labels, values):
    return {"metric": labels, "values": [[(T0 + timedelta(minutes=i)).timestamp(), str(v)] for i, v in enumerate(values)]}


def deploy(name, values):
    return series({"k8s_deployment_name": name}, values)


class FakePrometheus:
    """쿼리에 든 지표 이름으로 응답을 고른다. 이름 조건(pod=~)은 실제처럼 라벨에 맞춰 거른다."""

    def __init__(self, **by_metric):
        self.by_metric = by_metric
        self.queries = []

    def __call__(self, path, params):
        query = params["query"]
        self.queries.append(query)
        result = next((v for k, v in self.by_metric.items() if k in query), [])
        if match := re.search(r'pod(?:_name)?=~"([^"]+)"', query):
            result = [x for x in result if re.fullmatch(match[1], x["metric"].get("pod") or x["metric"]["k8s_pod_name"])]
        if match := re.search(r'k8s_deployment_name="([^"]+)"', query):
            result = [x for x in result if x["metric"]["k8s_deployment_name"] == match[1]]
        return {"status": "success", "data": {"resultType": "matrix", "result": result}}


def down():
    """payment 가 05:03 에 파드 0개가 된 상황."""
    return FakePrometheus(
        k8s_deployment_available=[deploy("payment", [1, 1, 1, 0, 0]), deploy("cart", [1] * 5), deploy("ad", [1] * 5)],
        k8s_deployment_desired=[deploy("payment", [1, 1, 1, 0, 0]), deploy("cart", [1] * 5), deploy("ad", [1] * 5)],
        k8s_container_restarts=[series({"k8s_pod_name": "cart-6ccd8d9cb-pp69k", "k8s_container_name": "cart"}, [2] * 5)],
        system_memory_usage_bytes=[series({"host_name": "n"}, [37, 38, 37])])


def make_tools(prom, k8s=None, clock=lambda: T0 + timedelta(days=1)):
    fetchers = {"prometheus": prom, **({"kubernetes": k8s} if k8s else {})}
    with mock.patch.dict(os.environ, {"KUBERNETES_URL": ""}):
        return InfraTools("otel-demo", fetchers=fetchers, clock=clock)


class ScriptedLLM:
    """정해 둔 차례로 답한다. 함수면 지금까지의 대화를 받아 답을 만들고, 예외면 던진다."""

    def __init__(self, *steps):
        self.steps, self.messages = list(steps), []

    async def __call__(self, messages, tools):
        self.messages = list(messages)
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step(messages) if callable(step) else step


def ask(tool, **args):
    return ToolRequest("확인할게요", tool, args)


def ids(messages):
    return [r["id"] for m in messages if m["role"] == "tool" for r in json.loads(m["content"]).get("records", [])]


def run(llm, tools=None, **kw):
    events: list[s.Event] = []
    report, calls = asyncio.run(infra.run(ALERT, SCOPE, events.append, llm=llm, tools=tools or make_tools(down()), **kw))
    return report, calls, events


class ToolTest(unittest.TestCase):
    def test_pod_pattern(self):
        for name, pod, ok in [("payment", "payment-84c9548bd4-v59hq", True), ("payment", "payment", True),
                              ("frontend", "frontend-proxy-6d8f9b7c5d-x2x4z", False), ("cart", "valkey-cart-6ccd8d9cb-pp69k", False),
                              ("opensearch", "opensearch-0", True), ("payment", "payment-84c9548bd4", True)]:
            self.assertEqual(bool(re.fullmatch(pod_pattern(name), pod)), ok, (name, pod))

    def test_stopped_program_is_found_with_time(self):
        out = make_tools(down()).execute("get_pod_status", {}, SCOPE)
        self.assertEqual(out.status, "ok")
        first = out.records[0]
        self.assertIn("payment: 실행 중인 파드 1개 → 0개 (05:03:00 UTC 부터, 설정된 개수 0개)", first.summary)
        self.assertEqual(first.at, T0 + timedelta(minutes=3))
        self.assertIn("ad, cart", out.records[1].summary)  # 나머지는 기록 하나로 묶는다
        self.assertIn("재시작 횟수가 늘어난 파드는 없다", out.summary)
        self.assertIn("종료 이유(OOMKilled 등)는 쿠버네티스 접속 정보가 없어", out.summary)

    def test_restart_inside_range(self):
        prom = down()
        prom.by_metric["k8s_container_restarts"] = [
            series({"k8s_pod_name": "recommendation-5f7b6f54d4-w5khp", "k8s_container_name": "r"}, [1, 1, 2, 3, 3])]
        out = make_tools(prom).execute("get_pod_status", {}, SCOPE)
        self.assertTrue(any("재시작 2회 (마지막 05:03:00 UTC, 누적 3회)" in r.summary for r in out.records))

    def test_termination_reason_from_kubernetes(self):
        pod = {"metadata": {"name": "recommendation-5f7b6f54d4-w5khp", "uid": "u"}, "status": {
            "phase": "Running", "startTime": "2026-12-22T04:00:00Z", "containerStatuses": [{
                "name": "r", "ready": True, "restartCount": 1, "state": {"running": {}},
                "lastState": {"terminated": {"reason": "OOMKilled", "exitCode": 137, "finishedAt": "2026-12-22T05:02:00Z"}}}]}}
        tools = make_tools(down(), lambda path, params: {"items": [pod]})
        self.assertIn("get_pod_events", [t["name"] for t in tools.specs()])
        self.assertTrue(any("OOMKilled" in r.summary for r in tools.execute("get_pod_status", {}, SCOPE).records))
        named = tools.execute("get_pod_status", {"name": "payment"}, SCOPE)
        self.assertFalse(any("OOMKilled" in r.summary for r in named.records))

    def test_termination_time_and_range_in_summary(self):
        """종료 시각이 없으면 AI 가 누적 재시작 중 예전 OOMKilled 인지 이번 것인지 가리지 못한다 (run-011)."""
        def pod(finished):
            return {"metadata": {"name": "recommendation-5f7b6f54d4-w5khp", "uid": "u"}, "status": {
                "phase": "Running", "startTime": "2026-12-22T04:00:00Z", "containerStatuses": [{
                    "name": "r", "ready": True, "restartCount": 6, "state": {"running": {}},
                    "lastState": {"terminated": {"reason": "OOMKilled", "exitCode": 137, "finishedAt": finished}}}]}}

        inside = make_tools(down(), lambda path, params: {"items": [pod("2026-12-22T05:02:00Z")]})
        text = " ".join(r.summary for r in inside.execute("get_pod_status", {}, SCOPE).records)
        self.assertIn("OOMKilled(exit 137, 05:02:00 UTC 종료 · 조사 구간 안)", text)
        before = make_tools(down(), lambda path, params: {"items": [pod("2026-12-21T23:00:00Z")]})
        text = " ".join(r.summary for r in before.execute("get_pod_status", {}, SCOPE).records)
        self.assertIn("23:00:00 UTC 종료 · 조사 구간 전", text)

    def test_current_oomkilled_is_marked(self):
        """재시작을 반복하면 마지막 종료는 Error 이고 OOMKilled 는 현재 상태에만 보이기도 한다 (run-014)."""
        item = {"metadata": {"name": "recommendation-5f7b6f54d4-pp8rd", "uid": "u"}, "status": {
            "phase": "Running", "startTime": "2026-12-22T04:00:00Z", "containerStatuses": [{
                "name": "r", "ready": False, "restartCount": 11,
                "state": {"terminated": {"reason": "OOMKilled", "exitCode": 137}},
                "lastState": {"terminated": {"reason": "Error", "exitCode": 3, "finishedAt": "2026-12-22T05:02:00Z"}}}]}}
        tools = make_tools(down(), lambda path, params: {"items": [item]})
        text = " ".join(r.summary for r in tools.execute("get_pod_status", {}, SCOPE).records)
        self.assertIn("마지막 종료 Error(exit 3, 05:02:00 UTC 종료 · 조사 구간 안)", text)
        self.assertIn("현재 terminated OOMKilled (지금 메모리 한도를 넘어 종료된 상태)", text)

    def test_events_by_program_name_include_deployment(self):
        def event(kind, name, reason):
            return {"metadata": {"name": f"{name}.1"}, "involvedObject": {"kind": kind, "name": name}, "reason": reason,
                    "type": "Normal", "message": "m", "firstTimestamp": "2026-12-22T05:03:00Z", "lastTimestamp": "2026-12-22T05:03:00Z"}

        items = [event("Deployment", "payment", "ScalingReplicaSet"), event("Pod", "cart-6ccd8d9cb-pp69k", "Started")]
        tools = make_tools(down(), lambda path, params: {"items": items})
        out = tools.execute("get_pod_events", {"name": "payment"}, SCOPE)
        self.assertEqual([r.raw["reason"] for r in out.records], ["ScalingReplicaSet"])
        self.assertEqual(tools.execute("get_pod_events", {"name": "ad"}, SCOPE).status, "empty")

    def test_events_hidden_without_kubernetes(self):
        tools = make_tools(down())
        self.assertNotIn("get_pod_events", [t["name"] for t in tools.specs()])
        with self.assertRaises(ToolArgError):
            tools.execute("get_pod_events", {}, SCOPE)

    def test_pod_memory_sorted_by_limit(self):
        prom = FakePrometheus(
            container_memory_working_set_bytes=[series({"pod": "cart-6ccd8d9cb-pp69k"}, [50 * MI] * 3),
                                                series({"pod": "recommendation-5f7b6f54d4-w5khp"}, [310 * MI, 495 * MI, 220 * MI])],
            container_spec_memory_limit_bytes=[series({"pod": "cart-6ccd8d9cb-pp69k"}, [500 * MI]),
                                               series({"pod": "recommendation-5f7b6f54d4-w5khp"}, [500 * MI])])
        out = make_tools(prom).execute("get_metrics", {"target": "pod", "metric": "memory"}, SCOPE)
        self.assertIn("recommendation-5f7b6f54d4-w5khp 메모리: 310Mi → 220Mi, 최고 495Mi (05:01:00 UTC, 한도 500Mi의 99%)",
                      out.records[0].summary)
        self.assertEqual(out.chart.points, [310, 495, 220])

    def test_alerted_service_is_always_included(self):
        """한도에 가까운 10개에 들지 않아도 알림이 온 서비스의 파드는 돌려준다."""
        names = [f"app{c}-6ccd8d9cb-pp69k" for c in "bcdfghjklmnp"]  # 한도의 80% 를 쓰는 12개
        use = {**{n: 80 for n in names}, "frontend-6ccd8d9cb-pp69k": 10, "frontend-proxy-6ccd8d9cb-pp69k": 10}
        prom = FakePrometheus(
            container_memory_working_set_bytes=[series({"pod": n}, [v * MI] * 3) for n, v in use.items()],
            container_spec_memory_limit_bytes=[series({"pod": n}, [100 * MI]) for n in use])
        args, scope = {"target": "pod", "metric": "memory"}, SCOPE.model_copy(update={"targets": ["frontend"]})
        out = make_tools(prom).execute("get_metrics", args, scope)
        pods = [r.raw["pod"] for r in out.records]
        self.assertEqual(len(pods), 11)
        self.assertEqual(pods[-1], "frontend-6ccd8d9cb-pp69k")  # frontend-proxy 는 다른 서비스다
        self.assertIn("알림이 온 frontend: frontend-6ccd8d9cb-pp69k 메모리: 10Mi → 10Mi", out.summary)

        top = make_tools(prom).execute("get_metrics", args, SCOPE.model_copy(update={"targets": ["appb"]}))
        self.assertEqual(len(top.records), 10)  # 이미 10개에 들었으면 두 번 넣지 않는다

        gone = make_tools(prom).execute("get_metrics", args, SCOPE.model_copy(update={"targets": ["payment"]}))
        self.assertIn("알림이 온 payment: memory 지표가 없어 확인하지 못했다", gone.summary)

    def test_node_memory_is_gauge(self):
        out = make_tools(down()).execute("get_metrics", {"target": "node", "metric": "memory"}, SCOPE)
        self.assertIsInstance(out.chart, s.GaugeChart)
        self.assertIn("노드 메모리: 37% → 37%, 최고 38%", out.summary)

    def test_empty_and_error_are_different(self):
        args = {"target": "pod", "metric": "cpu", "name": "nothing"}
        self.assertEqual(make_tools(FakePrometheus()).execute("get_metrics", args, SCOPE).status, "empty")
        self.assertEqual(make_tools(FakePrometheus()).execute("get_pod_status", {}, SCOPE).status, "empty")
        with mock.patch.dict(os.environ, {"PROMETHEUS_URL": "", "KUBERNETES_URL": ""}):
            for tool, a in (("get_metrics", args), ("get_pod_status", {})):
                self.assertEqual(InfraTools("otel-demo").execute(tool, a, SCOPE).status, "error")

    def test_bad_arguments(self):
        tools = make_tools(down())
        for tool, args in [("nope", {}), ("get_metrics", {"target": "pod"}), ("get_metrics", {"target": "disk", "metric": "cpu"}),
                           ("get_pod_status", {"pod": "x"}), ("get_pod_status", {"name": 'x"} or up{a="'}),
                           ("get_pod_status", {"start": "2026-12-22T05:00:00"}),
                           ("get_pod_status", {"start": END.isoformat(), "end": T0.isoformat()})]:
            with self.assertRaises(ToolArgError, msg=(tool, args)):
                tools.execute(tool, args, SCOPE)

    def test_live_incident_looks_until_now(self):
        for minutes, expected in ((3, END + timedelta(minutes=3)), (60, END), (-3, END)):
            tools = make_tools(down(), clock=lambda m=minutes: END + timedelta(minutes=m))
            self.assertEqual(tools._end(SCOPE), expected)


class InfraAgentTest(unittest.TestCase):
    def test_never_looks_past_now(self):
        """조사 범위의 끝이 아직 오지 않았으면 지금까지만 보고, 어디까지 봤는지 알려 준다."""
        current = END - timedelta(minutes=2)
        for args in ({}, {"end": END.isoformat()}):  # AI 가 끝 시각을 직접 적어도 같다
            tools, seen = make_tools(down(), clock=lambda: current), []
            tools._range = lambda query, start, end, real=tools._range: seen.append(end) or real(query, start, end)
            out = tools.execute("get_pod_status", args, SCOPE)
            self.assertEqual(set(seen), {current})
            self.assertIn(f"{current:%H:%M:%S} UTC 까지 확인한 결과다", out.summary)

    def test_normal_flow(self):
        llm = ScriptedLLM(
            ask("get_pod_status"), ask("get_metrics", target="node", metric="memory"),
            lambda m: FinalReport("payment 파드가 05:03 에 0개가 됐다",
                                  [{"cause": "payment 파드가 꺼짐", "confidence": "high", "evidence_ids": ids(m)[:2]}],
                                  [{"cause": "노드 자원 부족", "reason": "메모리 37%", "evidence_ids": ids(m)[-1:]}]))
        report, calls, events = run(llm)
        self.assertEqual(calls, 2)
        self.assertEqual([e.type for e in events],
                         ["agent_started", "tool_call", "tool_result", "tool_call", "tool_result", "agent_done"])
        self.assertEqual([e.call_id for e in events if isinstance(e, (s.ToolCall, s.ToolResult))],
                         ["infra-1", "infra-1", "infra-2", "infra-2"])
        self.assertEqual((report.agent, report.suspects[0].confidence, len(report.ruled_out)), ("infra", "high", 1))
        self.assertEqual(events[-1].report, report)
        system = llm.messages[0]["content"]
        self.assertIn("# 공통 규칙", system)
        self.assertIn("# 인프라 담당", system)

    def test_invented_evidence_is_removed(self):
        report, _, _ = run(ScriptedLLM(ask("get_pod_status"), lambda m: FinalReport("c", [
            {"cause": "payment 꺼짐", "confidence": "high", "evidence_ids": [ids(m)[0], "metric-made-up"]},
            {"cause": "노드 장애", "confidence": "low", "evidence_ids": ["node-made-up"]}])))
        self.assertEqual([(x.cause, len(x.evidence_ids), x.confidence) for x in report.suspects], [("payment 꺼짐", 1, "low")])
        self.assertTrue(any("metric-made-up" in u for u in report.unknowns))

    def test_tool_limit(self):
        steps = [ask("get_pod_status", name=n) for n in ("a", "b", "c", "d", "e", "f")]
        report, calls, events = run(ScriptedLLM(*steps, FinalReport("끝")))
        self.assertEqual(calls, 5)
        self.assertEqual(sum(isinstance(e, s.ToolCall) for e in events), 5)
        self.assertEqual(report.unknowns, [infra.NO_HIGH_NOTE])

    def test_repeating_same_call_ends(self):
        report, calls, _ = run(ScriptedLLM(*[ask("get_pod_status")] * 4))
        self.assertEqual(calls, 1)
        self.assertIn("도구 호출 규칙", report.unknowns[0])

    def test_bad_arguments_go_back_to_ai(self):
        llm = ScriptedLLM(ask("get_metrics", target="pod"), FinalReport("확인하지 못했다", unknowns=["자원"]))
        _, _, events = run(llm)
        self.assertIn("도구를 실행하지 못했다", events[2].summary)
        self.assertEqual(json.loads(llm.messages[-1]["content"])["status"], "error")

    def test_retry_round_uses_question_and_prior_records(self):
        prior = s.Record(id="metric-prior", source="prometheus", at=T0, summary="앞에서 본 기록")
        llm = ScriptedLLM(ask("get_pod_status", name="payment"), FinalReport(
            "c", [{"cause": "x", "confidence": "low", "evidence_ids": ["metric-prior"]}]))
        report, _, events = run(llm, round=1, question="payment 파드는 언제 꺼졌나요?", prior_records=[prior])
        self.assertEqual((events[0].round, events[1].call_id), (1, "infra-r1-1"))
        self.assertIn("payment 파드는 언제 꺼졌나요?", llm.messages[1]["content"])
        self.assertEqual(report.suspects[0].evidence_ids, ["metric-prior"])


class AICallFailureTest(unittest.TestCase):
    """AI 호출이 실패해도(네트워크, 키 오류, 한도 초과) 인프라 담당만 '확인 못 함'으로 끝나야 한다"""

    def test_failure_keeps_events_paired(self):
        for steps, types in (([], [s.AgentStarted, s.AgentDone]),
                             ([ask("get_pod_status")], [s.AgentStarted, s.ToolCall, s.ToolResult, s.AgentDone])):
            report, calls, events = run(ScriptedLLM(*steps, RuntimeError("rate limit")))
            self.assertEqual(calls, len(steps))
            self.assertEqual([type(e) for e in events], types)
            self.assertIn("인프라 AI 호출 실패", report.unknowns[0])


class EnabledTest(unittest.TestCase):
    def test_needs_api_key(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(infra.enabled())
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "x"}, clear=True):
            self.assertTrue(infra.enabled())
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "x", "INFRA_AGENT": "fake"}, clear=True):
            self.assertFalse(infra.enabled())


class GraphTest(unittest.TestCase):
    """LangGraph 안에서 인프라 담당만 진짜 AI(가짜 응답)로 돌려도 조사가 끝까지 가는지"""

    def test_full_run(self):
        import graph

        real_run = infra.run
        done = lambda m: FinalReport("payment 파드가 꺼졌다")  # noqa: E731

        async def approve(round):
            return s.ApprovalRequest(round=round, decision="approved")

        async def go():
            return [e async for e in graph.run(s.StartRequest(), approve)]

        for steps, conclusion in (([ask("get_pod_status"), done], "payment 파드가 꺼졌다"),
                                  ([RuntimeError("rate limit")], "인프라 조사를 끝내지 못했다")):
            async def scripted(alert, scope, write, steps=steps, **kw):
                return await real_run(alert, scope, write, llm=ScriptedLLM(*steps), tools=make_tools(down()))

            with mock.patch.object(infra, "enabled", return_value=True), mock.patch.object(infra, "run", scripted), \
                 mock.patch.object(fake, "DELAY", 0), mock.patch.object(fake, "MINUTE", 0):
                events = asyncio.run(go())
            reports = [e.report.conclusion for e in events if isinstance(e, s.AgentDone) and e.report.agent == "infra"]
            self.assertEqual(reports, [conclusion])
            self.assertEqual(events[-1].outcome, "recovered")


if __name__ == "__main__":
    unittest.main()

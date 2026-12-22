"""인프라 담당 AI 테스트. 실행: agent/ 에서  .venv/bin/python -m unittest tests.test_infra -v

진짜 OpenAI 대신 정해 둔 답을 차례로 돌려주는 가짜 AI(ScriptedClient)를 쓴다. 키가 없어도 돈다.
"""

import asyncio
import json
import os
import unittest
from types import SimpleNamespace
from unittest import mock

import fake
import schemas as s
from agents import infra
from agents import infra_fake_tools as tools

ALERT = fake.ALERT
SCOPE = s.Scope(start=fake.t(-30), end=fake.t(0), targets=["checkout", "payment", "kafka"])
START, END = SCOPE.start.isoformat(), SCOPE.end.isoformat()


def tool_call(tool: str, /, **args) -> SimpleNamespace:
    call = SimpleNamespace(id=f"call-{tool}", function=SimpleNamespace(name=tool, arguments=json.dumps(args)))
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=[call]))])


def answer(content: str | dict) -> SimpleNamespace:
    text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text, tool_calls=None))])


class ScriptedClient:
    """create 를 부를 때마다 정해 둔 응답을 하나씩 돌려준다. 받은 요청도 기록한다."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[dict] = []

    async def create(self, **kwargs):
        # messages 는 이후에도 계속 늘어나는 같은 리스트라, 부른 순간의 모습을 복사해 둔다
        self.requests.append({**kwargs, "messages": list(kwargs.get("messages", []))})
        return self.responses.pop(0)


REPORT = {
    "conclusion": "서버 자원은 충분하고, recommendation 재시작은 주문 경로와 관계없다",
    "suspects": [],
    "ruled_out": [
        {"cause": "서버 자원 부족", "reason": "노드 CPU 34%, 메모리 41%로 평소 범위", "evidence_ids": ["metric-node-cpu-1407"]},
        {"cause": "recommendation 재시작", "reason": "주문 경로(targets)에 없는 파드", "evidence_ids": ["k8s-recommendation-1402"]},
    ],
    "unknowns": [],
}


def run(client):
    events: list[s.Event] = []
    report, calls = asyncio.run(infra.run(ALERT, SCOPE, events.append, client=client, model="test"))
    return report, calls, events


class InfraAgentTest(unittest.TestCase):
    def test_normal_flow(self):
        client = ScriptedClient(
            tool_call("get_pod_events", thought="최근 재시작한 파드가 있는지 본다", namespace="otel-demo",
                      start=START, end=END, pod=None),
            tool_call("get_metrics", thought="노드 자원이 부족한지 본다", target="node", name="*", metric="cpu",
                      start=START, end=END),
            answer("조사 끝"),
            answer(REPORT),
        )
        report, calls, events = run(client)

        self.assertEqual(calls, 2)
        # Claude 최근 모델은 temperature=0 을 400 으로 거절한다 (#25)
        self.assertTrue(all("temperature" not in r for r in client.requests))
        self.assertEqual([e.type for e in events],
                         ["agent_started", "tool_call", "tool_result", "tool_call", "tool_result", "agent_done"])
        # tool_call 과 tool_result 는 call_id 로 짝을 이룬다
        self.assertEqual([e.call_id for e in events if isinstance(e, (s.ToolCall, s.ToolResult))],
                         ["infra-1", "infra-1", "infra-2", "infra-2"])
        first = events[1]
        self.assertEqual(first.thought, "최근 재시작한 파드가 있는지 본다")
        self.assertNotIn("thought", first.args)  # 생각은 화면용 칸으로 빼고 인자에는 남기지 않는다
        self.assertEqual(events[2].records[0].id, "k8s-recommendation-1402")
        self.assertEqual(report.agent, "infra")
        self.assertEqual(len(report.ruled_out), 2)
        self.assertEqual(events[-1].report, report)
        # 시스템 프롬프트에 공통 규칙과 인프라 담당 규칙이 모두 들어간다
        system = client.requests[0]["messages"][0]["content"]
        self.assertIn("# 공통 규칙", system)
        self.assertIn("# 인프라 담당", system)
        # 마지막 요청은 보고서 형식(JSON schema)으로 받는다
        self.assertEqual(client.requests[-1]["response_format"]["type"], "json_schema")

    def test_invented_evidence_is_removed(self):
        client = ScriptedClient(
            tool_call("get_pod_events", thought="재시작 확인", namespace="otel-demo", start=START, end=END, pod=None),
            answer("조사 끝"),
            answer({
                "conclusion": "recommendation 메모리 부족",
                "suspects": [
                    {"cause": "recommendation 메모리 부족", "confidence": "high",
                     "evidence_ids": ["k8s-recommendation-1402", "metric-made-up-9999"]},
                    {"cause": "노드 장애", "confidence": "low", "evidence_ids": ["node-made-up"]},
                ],
                "ruled_out": [],
                "unknowns": [],
            }),
        )
        report, _, _ = run(client)
        self.assertEqual([x.evidence_ids for x in report.suspects], [["k8s-recommendation-1402"]])
        self.assertIn("노드 장애 (근거 기록을 찾지 못함)", report.unknowns)

    def test_stops_after_max_tool_calls(self):
        call = tool_call("get_metrics", thought="또 본다", target="node", name="*", metric="cpu", start=START, end=END)
        client = ScriptedClient(*[call] * infra.MAX_TOOL_CALLS, answer(REPORT))
        report, calls, events = run(client)
        self.assertEqual(calls, infra.MAX_TOOL_CALLS)
        self.assertEqual(sum(isinstance(e, s.ToolCall) for e in events), infra.MAX_TOOL_CALLS)
        self.assertNotIn("tools", client.requests[-1])  # 마지막은 보고서 요청이다

    def test_bad_arguments_become_error_result(self):
        client = ScriptedClient(
            tool_call("get_metrics", thought="시간대 없이 부름", target="node", name="*", metric="cpu",
                      start="2026-12-17T13:37:00", end="2026-12-17T14:07:00"),
            answer("조사 끝"),
            answer({"conclusion": "확인하지 못했다", "suspects": [], "ruled_out": [], "unknowns": ["노드 자원"]}),
        )
        report, calls, events = run(client)
        result = events[2]
        self.assertIsInstance(result, s.ToolResult)
        self.assertIn("인자가 잘못됐습니다", result.summary)
        # AI 에게도 오류로 돌려줘서 고쳐 부를 수 있게 한다
        tool_msg = client.requests[1]["messages"][-1]
        self.assertEqual(json.loads(tool_msg["content"])["status"], "error")
        self.assertEqual(report.unknowns, ["노드 자원"])

    def test_broken_report_json(self):
        client = ScriptedClient(answer("조사 끝"), answer("이건 JSON 이 아님"))
        report, calls, _ = run(client)
        self.assertEqual(calls, 0)
        self.assertIn("AI 보고서 형식 오류", report.unknowns)


class FakeToolsTest(unittest.TestCase):
    def test_empty_is_not_error(self):
        out = tools.get_pod_events("otel-demo", SCOPE.start, SCOPE.end, pod="payment")
        self.assertEqual(out.status, "empty")
        self.assertIn("정상이라는 뜻은 아니다", out.summary)

    def test_time_range_filters_events(self):
        out = tools.get_pod_events("otel-demo", fake.t(-3), fake.t(0))
        self.assertEqual(out.status, "empty")  # 14:02 재시작은 14:04 이후 범위에 없다


class EnabledTest(unittest.TestCase):
    def test_needs_api_key(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(infra.enabled())
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "x"}, clear=True):
            self.assertTrue(infra.enabled())
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "x", "INFRA_AGENT": "fake"}, clear=True):
            self.assertFalse(infra.enabled())


class BrokenClient:
    """처음 몇 번은 정해 둔 응답을 주고, 그다음엔 OpenAI 호출이 실패한 것처럼 예외를 낸다."""

    def __init__(self, *responses, error: Exception):
        self.responses = list(responses)
        self.error = error

    async def create(self, **kwargs):
        if self.responses:
            return self.responses.pop(0)
        raise self.error


class AICallFailureTest(unittest.TestCase):
    """OpenAI 호출이 실패해도(네트워크, 키 오류, 한도 초과) 인프라 담당만 '확인 못 함'으로 끝나야 한다"""

    def test_failure_on_first_call(self):
        report, calls, events = run(BrokenClient(error=RuntimeError("401 Unauthorized")))
        self.assertEqual(calls, 0)
        self.assertEqual([type(e) for e in events], [s.AgentStarted, s.AgentDone])
        self.assertEqual(report.suspects, [])
        self.assertTrue(any("인프라 AI 호출 실패" in u for u in report.unknowns))

    def test_failure_after_tool_call_keeps_events_paired(self):
        client = BrokenClient(
            tool_call("get_pod_events", thought="재시작 확인", namespace="otel-demo", start=START, end=END, pod=None),
            error=TimeoutError("timed out"),
        )
        report, calls, events = run(client)
        self.assertEqual(calls, 1)
        # 시작 → 도구 호출 → 도구 결과 → 끝. 화면에 '조사 중'으로 멈춰 있는 담당이 없어야 한다
        self.assertEqual([type(e) for e in events], [s.AgentStarted, s.ToolCall, s.ToolResult, s.AgentDone])
        self.assertTrue(any("인프라 AI 호출 실패" in u for u in report.unknowns))


class GraphTest(unittest.TestCase):
    """LangGraph 뼈대 안에서 인프라 담당만 진짜 AI(가짜 응답)로 돌려도 조사가 끝까지 가는지"""

    def test_full_run_with_infra_agent(self):
        import graph

        client = ScriptedClient(
            tool_call("get_pod_events", thought="재시작 확인", namespace="otel-demo", start=START, end=END, pod=None),
            answer("조사 끝"),
            answer(REPORT),
        )
        real_run = infra.run

        async def run_with_script(alert, scope, write, **kw):
            return await real_run(alert, scope, write, client=client, model="test")

        async def approve(round):
            return s.ApprovalRequest(round=round, decision="approved")

        async def go():
            return [e async for e in graph.run(s.StartRequest(), approve)]

        with mock.patch.object(infra, "enabled", return_value=True), \
             mock.patch.object(infra, "run", run_with_script), \
             mock.patch.object(fake, "DELAY", 0), mock.patch.object(fake, "MINUTE", 0):
            events = asyncio.run(go())

        infra_done = [e for e in events if isinstance(e, s.AgentDone) and e.report.agent == "infra"]
        self.assertEqual(len(infra_done), 1)
        self.assertEqual(infra_done[0].report.conclusion, REPORT["conclusion"])
        self.assertIsInstance(events[-1], s.Finished)
        self.assertEqual(events[-1].outcome, "recovered")

    def test_infra_ai_failure_does_not_fail_investigation(self):
        import graph

        real_run = infra.run

        async def run_broken(alert, scope, write, **kw):
            return await real_run(alert, scope, write, client=BrokenClient(error=RuntimeError("rate limit")), model="test")

        async def approve(round):
            return s.ApprovalRequest(round=round, decision="approved")

        async def go():
            return [e async for e in graph.run(s.StartRequest(), approve)]

        with mock.patch.object(infra, "enabled", return_value=True), \
             mock.patch.object(infra, "run", run_broken), \
             mock.patch.object(fake, "DELAY", 0), mock.patch.object(fake, "MINUTE", 0):
            events = asyncio.run(go())

        self.assertIsInstance(events[-1], s.Finished)
        self.assertNotEqual(events[-1].outcome, "failed")
        infra_done = [e for e in events if isinstance(e, s.AgentDone) and e.report.agent == "infra"]
        self.assertEqual(len(infra_done), 1)


if __name__ == "__main__":
    unittest.main()

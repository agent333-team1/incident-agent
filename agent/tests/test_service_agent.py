"""서비스 담당 AI 테스트. 진짜 LLM, Jaeger, OpenSearch 없이 정해 둔 응답으로 돈다."""

import asyncio
from datetime import UTC, datetime

import schemas as s
from agents import service
from agents.dependency import FABRICATED_MARK, FinalReport, ToolRequest
from tools import common

T = datetime(2026, 12, 20, 7, 0, tzinfo=UTC)
ALERT = s.Alert(source="prometheus", service="checkout", rule="span_error_ratio", value="12.0%", fired_at=T)
SCOPE = s.Scope(start=T, end=T, targets=["checkout"])


def rec(id, summary):
    return s.Record(id=id, source="jaeger", at=T, summary=summary)


class FakeToolbox:
    def __init__(self):
        self.ran = []

    def specs(self):
        return [{"name": n, "description": n, "parameters": {"type": "object", "properties": {}, "required": []}}
                for n in ("search_traces", "get_trace", "get_logs", "query_range", "query_instant", "get_events")]

    def execute(self, name, args, scope):
        self.ran.append(name)
        records = {"search_traces": [rec("trace-1", "checkout PlaceOrder 오류")],
                   "get_trace": [rec("span-pay-1", "payment Charge 오류: Invalid token")]}.get(name, [])
        return common.ToolOutput(status="ok" if records else "empty", summary=f"{name} {len(records)}건", records=records)


def scripted(*steps):
    seen = []

    async def llm(messages, tools):
        seen.append([t["name"] for t in tools])
        return steps[len(seen) - 1]

    llm.seen = seen
    return llm


def run(llm, box=None):
    box = box or FakeToolbox()
    return asyncio.run(service.investigate(ALERT, SCOPE, llm, box, clock=lambda: T)), box


GOOD = FinalReport(
    conclusion="checkout 에러 12%는 payment Charge 실패에서 시작",
    suspects=[{"cause": "payment: Charge 실패", "confidence": "high", "evidence_ids": ["trace-1", "span-pay-1"]}],
)


def test_happy_path_events_and_report_are_service():
    llm = scripted(ToolRequest("에러 트레이스", "search_traces", {"service": "checkout", "errors_only": True}),
                   ToolRequest("한 개 열어 봄", "get_trace", {"trace_id": "ab"}), GOOD)
    result, box = run(llm)
    kinds = [type(e).__name__ for e in result.events]
    assert kinds == ["AgentStarted", "ToolCall", "ToolResult", "ToolCall", "ToolResult", "AgentDone"]
    assert all(getattr(e, "agent", "service") == "service" for e in result.events)
    assert result.report.agent == "service"
    assert result.report.suspects[0].confidence == "high"
    assert [e.call_id for e in result.events if isinstance(e, s.ToolCall)] == ["service-1", "service-2"]
    assert box.ran == ["search_traces", "get_trace"] and result.tool_calls == 2


def test_only_service_tools_are_offered_and_others_blocked():
    llm = scripted(ToolRequest("파드 이벤트", "get_events", {}), GOOD)
    result, box = run(llm)
    assert "get_events" not in llm.seen[0] and "get_logs" in llm.seen[0]
    assert box.ran == [] and result.tool_calls == 0


def test_fabricated_evidence_is_dropped_and_marked():
    llm = scripted(ToolRequest("에러 트레이스", "search_traces", {"service": "checkout"}),
                   FinalReport(conclusion="c", suspects=[{"cause": "x", "confidence": "high", "evidence_ids": ["trace-1", "made-up"]}]))
    result, _ = run(llm)
    assert result.report.suspects[0].evidence_ids == ["trace-1"]
    assert result.report.suspects[0].confidence == "low"
    assert any(u.startswith(FABRICATED_MARK) for u in result.report.unknowns)


def test_llm_error_ends_with_agent_done():
    async def broken(messages, tools):
        raise TimeoutError("느림")

    result, _ = run(broken)
    assert isinstance(result.events[-1], s.AgentDone) and result.report.agent == "service"
    assert result.report.unknowns


def test_tool_budget_is_five():
    steps = [ToolRequest(f"t{i}", "get_logs", {"service": "checkout", "keyword": str(i)}) for i in range(8)] + [GOOD]
    result, box = run(scripted(*steps))
    assert len(box.ran) == 5


def test_enabled_respects_switch(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setenv("SERVICE_AGENT", "fake")
    assert not service.enabled()
    monkeypatch.setenv("SERVICE_AGENT", "real")
    assert service.enabled()
    monkeypatch.delenv("OPENAI_API_KEY")
    assert not service.enabled()


def test_scope_for_replaces_example_scope_but_keeps_matching_one():
    from datetime import timedelta
    old = s.Scope(start=T - timedelta(days=3), end=T - timedelta(days=3), targets=["kafka"])
    fixed = service.scope_for(ALERT, old)
    assert fixed.start == T - timedelta(minutes=15) and fixed.end == T + timedelta(minutes=1) and fixed.targets == ["checkout"]
    good = s.Scope(start=T - timedelta(minutes=30), end=T, targets=["checkout", "payment"])
    assert service.scope_for(ALERT, good) == good


def test_no_high_suspect_never_leaves_unknowns_empty():
    medium = FinalReport(conclusion="c", suspects=[{"cause": "x", "confidence": "medium", "evidence_ids": ["trace-1"]}])
    result, _ = run(scripted(ToolRequest("t", "search_traces", {"service": "checkout"}), medium))
    assert result.report.unknowns == [service.NO_HIGH_NOTE]
    result, _ = run(scripted(FinalReport(conclusion="아무것도 못 찾음")))
    assert result.report.unknowns == [service.NO_HIGH_NOTE]
    result, _ = run(scripted(ToolRequest("t", "search_traces", {"service": "checkout"}),
                             ToolRequest("t2", "get_trace", {"trace_id": "ab"}), GOOD))
    assert result.report.unknowns == []


def test_two_runbook_lookups_are_free_and_call_ids_unique(monkeypatch):
    """기록 확인 5번을 다 써도 RunBook 두 번째 조회(예외 문구로)는 된다. 세 번째는 막힌다."""
    monkeypatch.setenv("RUNBOOK_URL", "http://archive/reports/api/runbook")
    look = [ToolRequest("r", "search_runbook", {"service": x}) for x in ("checkout", "product-catalog", "payment")]
    logs = [ToolRequest(f"t{i}", "get_logs", {"service": "checkout", "keyword": str(i)}) for i in range(5)]
    result, box = run(scripted(look[0], *logs, look[1], look[2], GOOD))
    assert box.ran == ["search_runbook"] + ["get_logs"] * 5 + ["search_runbook"]
    ids = [e.call_id for e in result.events if e.type == "tool_call"]
    assert len(ids) == len(set(ids)) == 7


def test_runbook_card_is_never_evidence(monkeypatch):
    """RunBook 카드는 힌트다. 근거 목록에서 빠지고, 카드만 댄 의심은 확신을 받지 못하고, 지휘관에게 가는 기록에도 없다."""
    import graph
    monkeypatch.setenv("RUNBOOK_URL", "http://archive/reports/api/runbook")

    class Box(FakeToolbox):
        def execute(self, name, args, scope):
            if name == "search_runbook":
                card = s.Record(id="runbook-rb-payment-1", source="runbook", at=T, summary="원인: payment")
                return common.ToolOutput(status="ok", summary="1건", records=[card])
            return super().execute(name, args, scope)

    steps = (ToolRequest("r", "search_runbook", {"service": "checkout"}), ToolRequest("a", "search_traces", {}),
             ToolRequest("b", "get_trace", {"trace_id": "x"}))
    report = FinalReport(conclusion="RunBook rb-payment-1 와 같은 유형", suspects=[
        {"cause": "payment: 거절", "confidence": "high", "evidence_ids": ["runbook-rb-payment-1", "trace-1", "span-pay-1"]},
        {"cause": "cart: 카드만 봄", "confidence": "high", "evidence_ids": ["runbook-rb-payment-1"]}])
    result, _ = run(scripted(*steps, report), Box())
    assert [(x.cause, x.confidence, x.evidence_ids) for x in result.report.suspects] == [
        ("payment: 거절", "high", ["trace-1", "span-pay-1"])]
    assert not any(FABRICATED_MARK in u for u in result.report.unknowns)
    assert [r["id"] for r in graph.records_in(result.events)] == ["trace-1", "span-pay-1"]
    assert any(r.id == "runbook-rb-payment-1" for e in result.events if e.type == "tool_result" for r in e.records)  # 화면에는 남는다

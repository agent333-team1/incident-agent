"""서비스 담당 AI. 경보가 울린 서비스의 에러 스팬·예외·에러 로그를 따라가 실패가 시작된 곳을 보고한다.

    생각 → 도구 실행 → 결과 확인 (최대 5번) → 보고서(AgentReport, agent="service")

- 프롬프트: prompts/common.md + prompts/service.md
- 도구: agents/toolbox.py 의 조회 Tool 중 트레이스·로그·지표만 (쿠버네티스는 인프라 담당 몫이라 뺀다).
- 의존성 AI(agents/dependency.py)와 같은 모양(ToolRequest, FinalReport, 보고 검증 build_report)을 재사용한다.
  의존성 쪽 조사 루프는 담당 이름이 고정돼 있어, 같은 규칙의 루프를 여기 따로 둔다.
- LLM: agents/llm_openai.py (OpenAI 호환). OPENAI_API_KEY 가 없거나 SERVICE_AGENT=fake 면 graph.py 가 가짜 조사를 쓴다.
"""

import asyncio
import json
import os
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import schemas as s
from agents import llm_openai
from agents.dependency import (
    LLM,
    MAX_IDLE_TURNS,
    MAX_ROUNDS,
    MAX_TOOL_CALLS,
    Emit,
    FinalReport,
    Investigation,
    Message,
    ToolRequest,
    Violation,
    build_report,
    build_user_message,
    fallback_report,
    tool_message,
)
from agents.toolbox import ToolArgError, Toolbox
from tools import common

AGENT: s.AgentName = "service"
ALLOWED_TOOLS = {"search_traces", "get_trace", "get_logs", "query_range", "query_instant"}
PROMPTS_DIR = Path(__file__).resolve().parents[1] / "prompts"


FREE_LOOKUPS = 2  # RunBook 조회 2번(알림 서비스로, 예외 문구로)은 도구 횟수에 세지 않는다. 실제 기록 확인 5번을 그대로 남긴다


def free_lookup(tool: str, lookups: int) -> bool:
    return tool == "search_runbook" and lookups < FREE_LOOKUPS


def without_cards(final: FinalReport, cards: set[str]) -> FinalReport:
    """근거 목록에서 RunBook 카드를 뺀다. 카드는 과거 사례라서 이번 장애의 근거가 아니다."""
    def strip(items: list) -> list:
        return [{**x, "evidence_ids": [i for i in x.get("evidence_ids") or [] if i not in cards]} if isinstance(x, dict) else x
                for x in items]
    return replace(final, suspects=strip(final.suspects), ruled_out=strip(final.ruled_out))


def allowed_tools() -> set[str]:
    """서비스 담당이 쓸 도구. RunBook 은 RUNBOOK_URL 이 있을 때만 준다 (녹화 재생 평가에서는 끈다: 카드에 정답이 있다)."""
    return ALLOWED_TOOLS | ({"search_runbook"} if os.getenv("RUNBOOK_URL", "").strip() else set())


def enabled() -> bool:
    """진짜 AI 를 쓸지. 키가 없거나 SERVICE_AGENT=fake 이면 가짜 조사를 쓴다."""
    return bool(os.getenv("OPENAI_API_KEY")) and os.getenv("SERVICE_AGENT", "real") != "fake"


def now() -> datetime:
    return datetime.now(UTC)


def system_prompt() -> str:
    return "\n\n---\n\n".join((PROMPTS_DIR / n).read_text(encoding="utf-8").strip() for n in ("common.md", "service.md"))


NO_HIGH_NOTE = "확신(high)할 근거가 부족하다: 서로 다른 기록 2개 이상이 같은 원인을 가리키지 않았다"


def as_service(report: s.AgentReport) -> s.AgentReport:
    """담당 이름을 service 로 바꾸고, high 의심이 없는데 unknowns 가 비었으면 한 줄을 채운다.
    지휘관은 high 가 없으면 unknowns 가 있는 담당에게 재조사를 묻는다 (비어 있으면 재조사할 곳을 못 찾는다)."""
    unknowns = list(report.unknowns)
    if not unknowns and not any(x.confidence == "high" for x in report.suspects):
        unknowns.append(NO_HIGH_NOTE)
    return report.model_copy(update={"agent": AGENT, "unknowns": unknowns})


async def investigate(
    alert: s.Alert,
    scope: s.Scope,
    llm: LLM,
    toolbox: Toolbox,
    *,
    round: int = 0,
    question: str | None = None,
    prior_records: Sequence[s.Record] = (),
    emit: Emit | None = None,
    clock: Callable[[], datetime] = now,
) -> Investigation:
    """조사를 한 라운드 돌린다. LLM 오류나 규칙 위반도 예외 대신 AgentDone 으로 끝나고 이유는 unknowns 에 남는다."""
    if round not in range(MAX_ROUNDS + 1):
        raise ValueError(f"round 는 0~{MAX_ROUNDS} 여야 합니다")
    events: list[s.Event] = []
    violations: list[Violation] = []
    known = {r.id: r for r in prior_records}
    prefix = f"{AGENT}-" if round == 0 else f"{AGENT}-r{round}-"
    allowed = allowed_tools()
    specs = [t for t in toolbox.specs() if t["name"] in allowed]
    messages: list[Message] = [{"role": "system", "content": system_prompt()},
                               {"role": "user", "content": build_user_message(alert, scope, round, question)}]

    async def put(event: s.Event) -> None:
        events.append(event)
        if emit:
            await emit(event)

    await put(s.AgentStarted(at=clock(), agent=AGENT, round=round))
    calls, lookups, idle, seen = 0, 0, 0, set()
    final: FinalReport | None = None
    failure: str | None = None
    while final is None and failure is None:
        try:
            step = await llm(messages, specs)
        except Exception as error:  # 네트워크, 한도 등. 조사 전체를 죽이지 않는다
            violations.append(Violation("llm_error", f"{type(error).__name__}: {common.clean_text(str(error), 150)}"))
            failure = f"LLM 호출에 실패해 조사를 마치지 못했다 ({type(error).__name__})"
            break
        if isinstance(step, FinalReport):
            final = step
            break
        if not isinstance(step, ToolRequest):
            violations.append(Violation("invalid_report", f"도구 요청도 보고도 아닌 값 ({type(step).__name__})"))
            failure = "LLM 의 응답 형식이 잘못되어 조사를 마치지 못했다"
            break
        messages.append({"role": "assistant", "content": json.dumps(
            {"thought": step.thought, "tool": step.tool, "args": step.args}, ensure_ascii=False, default=str)})

        key = (step.tool, json.dumps(step.args, sort_keys=True, ensure_ascii=False, default=str))
        blocked = None
        if step.tool not in allowed:
            blocked = f"서비스 담당은 {', '.join(sorted(allowed))} 만 쓴다. 다른 담당의 일은 unknowns 에 넘겨라"
        elif calls >= MAX_TOOL_CALLS and not free_lookup(step.tool, lookups):
            blocked = f"도구는 최대 {MAX_TOOL_CALLS}번만 쓸 수 있고 다 썼다. 지금까지의 기록으로 submit_report 하라"
        elif key in seen:
            blocked = "같은 조건으로 이미 호출했다. 다른 조건을 쓰거나 submit_report 하라"
        if blocked:
            idle += 1
            messages.append({"role": "tool", "content": json.dumps({"blocked": blocked}, ensure_ascii=False)})
            if idle >= MAX_IDLE_TURNS:
                violations.append(Violation("budget_exceeded", f"막힌 도구 요청 {idle}번 (호출 {calls}번)"))
                failure = "도구 호출 규칙을 지키지 않아 조사를 마치지 못했다"
            continue

        seen.add(key)
        if free_lookup(step.tool, lookups):
            lookups += 1
        else:
            calls += 1
        call_id = f"{prefix}{calls + lookups}"
        await put(s.ToolCall(at=clock(), agent=AGENT, call_id=call_id, thought=step.thought, tool=step.tool,
                             args=step.args if isinstance(step.args, dict) else {}))
        try:
            out = await asyncio.to_thread(toolbox.execute, step.tool, step.args, scope)
            result = s.ToolResult(at=clock(), agent=AGENT, call_id=call_id, summary=out.summary, records=out.records,
                                  chart=out.chart)
            content = tool_message(step, out.status, out.summary, out.records, out.error_kind)
            known.update((r.id, r) for r in out.records)
        except ToolArgError as error:
            summary = f"도구를 실행하지 못했다 (호출이 잘못됨: {common.clean_text(str(error), 200)})"
            result = s.ToolResult(at=clock(), agent=AGENT, call_id=call_id, summary=summary, records=[])
            content = tool_message(step, "error", summary, [], "args")
        await put(result)
        messages.append({"role": "tool", "content": content})

    if final is not None:
        cards = {i for i, r in known.items() if r.source == "runbook"}
        report, found = build_report(without_cards(final, cards), set(known) - cards)
        violations += found
    else:
        report = fallback_report(failure or "조사를 마치지 못했다")
    report = as_service(report)
    await put(s.AgentDone(at=clock(), report=report))
    return Investigation(events, report, violations, known, calls)


LOOKBACK = timedelta(minutes=15)


def scope_for(alert: s.Alert, scope: s.Scope) -> s.Scope:
    """router 가 준 조사 범위가 알림 시각을 담지 못하면(지금 router 는 가짜라 예시 시각을 준다)
    알림 시각 기준 15분 전 ~ 1분 뒤, 대상은 알림 서비스로 바꾼다. 맞는 범위면 그대로 쓴다."""
    fired = alert.fired_at
    if scope.start <= fired <= scope.end + timedelta(minutes=5):
        return scope
    return s.Scope(start=fired - LOOKBACK, end=fired + timedelta(minutes=1), targets=[alert.service])


async def run(alert: s.Alert, scope: s.Scope, write: Callable[[s.Event], None], *, llm: LLM | None = None,
              toolbox: Toolbox | None = None, round: int = 0, question: str | None = None,
              prior_records: Sequence[s.Record] = ()) -> tuple[s.AgentReport, int]:
    """graph.py 에서 부른다. 화면 이벤트는 write 로 보내고 (보고서, 도구 호출 횟수)를 돌려준다.
    재조사(round 1~2)는 지휘관의 질문과 앞 라운드까지의 기록(prior_records)을 받는다."""

    async def emit(event: s.Event) -> None:
        write(event)

    result = await investigate(alert, scope_for(alert, scope), llm or llm_openai.make_llm(),
                               toolbox or Toolbox(defaults={"namespace": os.getenv("K8S_NAMESPACE", "otel-demo")},
                                                  extra=tuple(allowed_tools() - ALLOWED_TOOLS)),
                               round=round, question=question, prior_records=prior_records, emit=emit)
    return result.report, result.tool_calls

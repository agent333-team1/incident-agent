"""인프라 담당 AI. 꺼진 파드, 파드 재시작, 메모리 초과 종료(OOMKilled), CPU·메모리를 조사해 AgentReport 를 낸다.

    생각 → 도구 실행 → 결과 확인  (최대 MAX_TOOL_CALLS 번)  →  보고서(AgentReport)

- 프롬프트: prompts/common.md(공통 규칙) + prompts/infra.md(인프라 담당의 조사 순서)
- 도구: agents/infra_tools.py. 실제 Prometheus(필수)와 쿠버네티스(있으면)를 조회한다.
- LLM 과 보고 검증은 서비스·의존성 담당과 같은 것(agents/llm_openai.py, dependency.build_report)을 쓴다.
- 화면 이벤트: agent_started → (tool_call → tool_result) 반복 → agent_done 을 write 로 바로 보낸다.
- OPENAI_API_KEY 가 없으면 enabled() 가 False 라서 graph.py 가 fake.agent 를 쓴다.
"""

import asyncio
import json
import logging
import os
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import schemas as s
from agents import llm_openai
from agents.dependency import (
    LLM,
    MAX_IDLE_TURNS,
    MAX_TOOL_CALLS,
    FinalReport,
    Message,
    build_report,
    build_user_message,
    tool_message,
)
from agents.infra_tools import InfraTools
from agents.service import scope_for
from agents.toolbox import ToolArgError
from tools import common

NAME: s.AgentName = "infra"
PROMPTS = Path(__file__).resolve().parent.parent / "prompts"
NO_HIGH_NOTE = "인프라 쪽에서 확신(high)할 원인을 찾지 못했다"

Write = Callable[[s.Event], None]
log = logging.getLogger(__name__)


def enabled() -> bool:
    """진짜 AI 를 쓸지. 키가 없거나 INFRA_AGENT=fake 이면 가짜 조사를 쓴다."""
    return bool(os.getenv("OPENAI_API_KEY")) and os.getenv("INFRA_AGENT", "real") != "fake"


def default_client() -> Any:
    from openai import AsyncOpenAI

    # 기본값은 10분 기다리고 2번 다시 시도라, 응답이 없으면 조사 전체가 너무 오래 멈춘다
    return AsyncOpenAI(timeout=90, max_retries=1).chat.completions


def now() -> datetime:
    return datetime.now(UTC)


def system_prompt() -> str:
    return "\n\n---\n\n".join((PROMPTS / n).read_text(encoding="utf-8").strip() for n in ("common.md", "infra.md"))


async def run(
    alert: s.Alert,
    scope: s.Scope,
    write: Write,
    *,
    llm: LLM | None = None,
    tools: InfraTools | None = None,
    round: int = 0,
    question: str | None = None,
    prior_records: Sequence[s.Record] = (),
) -> tuple[s.AgentReport, int]:
    """인프라 담당 조사를 한 번 한다. 화면 이벤트는 write 로 보내고 (보고서, 도구 호출 횟수)를 돌려준다.

    재조사면 round(1~2)와 지휘관의 question, 앞에서 받은 prior_records 를 준다.
    AI 호출이 실패해도(네트워크, 키 오류, 한도 초과, 시간 초과) 예외를 올려보내지 않는다. 올려보내면 조사 전체가
    failed 로 끝나 다른 담당 결과까지 버려진다. 대신 unknowns 에 이유를 적은 보고서로 끝낸다.
    """
    write(s.AgentStarted(at=now(), agent=NAME, round=round))
    progress = {"calls": 0}
    try:
        report = await _investigate(alert, scope_for(alert, scope), write, progress, llm, tools, round, question, prior_records)
    except Exception as error:  # noqa: BLE001  어떤 실패든 이 담당만 '확인 못 함'으로 끝낸다
        log.exception("인프라 AI 호출 실패")
        report = failed(f"인프라 AI 호출 실패 ({type(error).__name__}). 파드 상태와 CPU·메모리를 확인하지 못함")
    write(s.AgentDone(at=now(), report=report))  # 실패해도 보낸다. 안 보내면 화면에서 '조사 중'으로 멈춰 있다
    return report, progress["calls"]


def failed(reason: str) -> s.AgentReport:
    return s.AgentReport(agent=NAME, conclusion="인프라 조사를 끝내지 못했다", suspects=[], ruled_out=[], unknowns=[reason])


async def _investigate(alert: s.Alert, scope: s.Scope, write: Write, progress: dict[str, int], llm: LLM | None,
                       tools: InfraTools | None, round: int, question: str | None,
                       prior_records: Sequence[s.Record]) -> s.AgentReport:
    """도구를 부르며 조사하고 보고서를 만든다. 부른 횟수는 실패해도 알 수 있게 progress 에 바로 적는다."""
    llm = llm or llm_openai.make_llm(default_client())
    tools = tools or InfraTools(os.getenv("K8S_NAMESPACE", "otel-demo"))
    messages: list[Message] = [{"role": "system", "content": system_prompt()},
                               {"role": "user", "content": build_user_message(alert, scope, round, question)}]
    known = {r.id for r in prior_records}
    seen: set[str] = set()
    prefix = f"{NAME}-" if round == 0 else f"{NAME}-r{round}-"
    idle = 0

    while True:
        step = await llm(messages, tools.specs())
        if isinstance(step, FinalReport):
            report, _ = build_report(step, known)
            unknowns = report.unknowns
            # 지휘관은 unknowns 가 있는 담당에게만 재조사를 묻는다. 원인도 배제한 것도 없는데 비어 있으면 채운다
            if not unknowns and not report.ruled_out and not any(x.confidence == "high" for x in report.suspects):
                unknowns = [NO_HIGH_NOTE]
            return report.model_copy(update={"agent": NAME, "unknowns": unknowns})

        messages.append({"role": "assistant", "content": json.dumps(
            {"thought": step.thought, "tool": step.tool, "args": step.args}, ensure_ascii=False)})
        key = json.dumps([step.tool, step.args], sort_keys=True, ensure_ascii=False)
        blocked = None
        if progress["calls"] >= MAX_TOOL_CALLS:
            blocked = f"도구는 최대 {MAX_TOOL_CALLS}번만 쓸 수 있고 다 썼다. 지금까지의 기록으로 submit_report 하라"
        elif key in seen:
            blocked = "같은 조건으로 이미 호출했다. 다른 조건을 쓰거나 submit_report 하라"
        if blocked:
            idle += 1
            if idle >= MAX_IDLE_TURNS:
                return failed("도구 호출 규칙(최대 5번, 같은 조건 반복 금지)을 지키지 않아 조사를 마치지 못했다")
            messages.append({"role": "tool", "content": json.dumps({"blocked": blocked}, ensure_ascii=False)})
            continue

        seen.add(key)
        progress["calls"] += 1
        call_id = f"{prefix}{progress['calls']}"
        write(s.ToolCall(at=now(), agent=NAME, call_id=call_id, thought=step.thought or "다음 기록을 확인할게요",
                         tool=step.tool, args=step.args))
        try:
            out = await asyncio.to_thread(tools.execute, step.tool, step.args, scope)
            summary, records, chart = out.summary, out.records, out.chart
            content = tool_message(step, out.status, summary, records, out.error_kind)
        except ToolArgError as error:  # AI 가 고쳐 부를 수 있게 이유를 돌려준다
            summary, records, chart = f"도구를 실행하지 못했다 ({common.clean_text(str(error), 200)})", [], None
            content = tool_message(step, "error", summary, [], "args")
        known.update(r.id for r in records)
        write(s.ToolResult(at=now(), agent=NAME, call_id=call_id, summary=summary, records=records, chart=chart))
        messages.append({"role": "tool", "content": content})

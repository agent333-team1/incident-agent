"""인프라 담당 AI. 파드 재시작, 메모리 초과 종료(OOMKilled), CPU·메모리를 조사해 AgentReport 를 낸다.

    생각 → 도구 실행 → 결과 확인  (최대 MAX_TOOL_CALLS 번)  →  보고서(AgentReport)

- 프롬프트: prompts/common.md(공통 규칙) + prompts/infra.md(인프라 담당의 조사 순서)
- 도구: 지금은 agents/infra_fake_tools.py 의 가짜 도구. C 의 진짜 도구가 나오면 TOOLS 의 함수만 바꾼다.
- 화면 이벤트: agent_started → (tool_call → tool_result) 반복 → agent_done 을 write 로 바로 보낸다.
- OPENAI_API_KEY 가 없으면 enabled() 가 False 라서 graph.py 가 예전처럼 fake.agent 를 쓴다.
"""

import json
import logging
import os
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

import schemas as s
from agents import infra_fake_tools as tools

NAME: s.AgentName = "infra"
MAX_TOOL_CALLS = 5  # prompts/common.md "도구는 최대 5번 부른다"
PROMPTS = Path(__file__).resolve().parent.parent / "prompts"

Write = Callable[[s.Event], None]
log = logging.getLogger(__name__)


class ChatClient(Protocol):
    """openai.AsyncOpenAI 의 chat.completions.create 만 쓴다. 테스트에서는 가짜로 바꾼다."""

    async def create(self, **kwargs: Any) -> Any: ...


def enabled() -> bool:
    """진짜 AI 를 쓸지. 키가 없거나 INFRA_AGENT=fake 이면 가짜 조사를 쓴다."""
    return bool(os.getenv("OPENAI_API_KEY")) and os.getenv("INFRA_AGENT", "real") != "fake"


def default_client() -> ChatClient:
    from openai import AsyncOpenAI

    # 기본값은 10분 기다리고 2번 다시 시도라, 응답이 없으면 조사 전체가 너무 오래 멈춘다
    return AsyncOpenAI(timeout=60, max_retries=1).chat.completions


def now() -> datetime:
    return datetime.now(timezone.utc)


# ---- 도구 설명 (AI 에게 보여 주는 것) ----

_TIME = {"type": "string", "description": "시간대가 있는 ISO 시각. 예: 2026-12-17T13:37:00+09:00"}
_THOUGHT = {"type": "string", "description": "이 도구로 무엇을 확인하려는지 한 문장. 화면에 그대로 보인다"}

TOOL_SPECS = [
    {
        "type": "function",
        "function": {
            "name": "get_pod_events",
            "description": "파드 재시작, 종료 이유(OOMKilled 등), 쿠버네티스 이벤트를 시간 범위 안에서 조회한다.",
            "parameters": {
                "type": "object",
                "properties": {
                    "thought": _THOUGHT,
                    "namespace": {"type": "string", "description": "쿠버네티스 namespace. 예: otel-demo"},
                    "start": _TIME,
                    "end": _TIME,
                    "pod": {"type": ["string", "null"], "description": "파드 이름. 비우면(null) 전체"},
                },
                "required": ["thought", "namespace", "start", "end", "pod"],
                "additionalProperties": False,
            },
            "strict": True,
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_metrics",
            "description": "파드 또는 노드의 CPU·메모리 추세와 한도를 조회한다.",
            "parameters": {
                "type": "object",
                "properties": {
                    "thought": _THOUGHT,
                    "target": {"type": "string", "enum": ["pod", "node"]},
                    "name": {"type": "string", "description": "파드 이름. node 면 아무 값이나 (예: *)"},
                    "metric": {"type": "string", "enum": ["cpu", "memory"]},
                    "start": _TIME,
                    "end": _TIME,
                },
                "required": ["thought", "target", "name", "metric", "start", "end"],
                "additionalProperties": False,
            },
            "strict": True,
        },
    },
]

TIME_ARGS = ("start", "end")


def call_tool(name: str, args: dict[str, Any]) -> tools.ToolOutput:
    """AI 가 고른 도구를 실행한다. 잘못된 인자는 예외 대신 status=error 로 돌려줘서 AI 가 고쳐 부르게 한다."""
    fn = {"get_pod_events": tools.get_pod_events, "get_metrics": tools.get_metrics}.get(name)
    if fn is None:
        return tools.ToolOutput(status="error", error_kind="input", summary=f"없는 도구입니다: {name}")
    try:
        kwargs = {k: (datetime.fromisoformat(v) if k in TIME_ARGS else v) for k, v in args.items()}
        return fn(**kwargs)
    except (TypeError, ValueError) as error:
        return tools.ToolOutput(status="error", error_kind="input", summary=f"인자가 잘못됐습니다: {error}")


# ---- 보고서 모양 (AI 가 마지막에 쓰는 것) ----

_EVIDENCE = {"type": "array", "items": {"type": "string"}, "description": "도구가 돌려준 기록 ID 그대로"}
REPORT_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "agent_report",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "conclusion": {"type": "string"},
                "suspects": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "cause": {"type": "string"},
                            "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                            "evidence_ids": _EVIDENCE,
                        },
                        "required": ["cause", "confidence", "evidence_ids"],
                        "additionalProperties": False,
                    },
                },
                "ruled_out": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "cause": {"type": "string"},
                            "reason": {"type": "string"},
                            "evidence_ids": _EVIDENCE,
                        },
                        "required": ["cause", "reason", "evidence_ids"],
                        "additionalProperties": False,
                    },
                },
                "unknowns": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["conclusion", "suspects", "ruled_out", "unknowns"],
            "additionalProperties": False,
        },
    },
}


def build_report(draft: dict[str, Any], seen: set[str]) -> s.AgentReport:
    """AI 의 보고서 초안을 검사해 AgentReport 로 만든다.

    도구가 돌려주지 않은 기록 ID(지어낸 ID)는 지우고, 근거가 하나도 안 남은 항목은 확인하지 못한 것으로 옮긴다.
    (prompts/common.md "기록 ID를 지어내거나 고쳐 쓰지 않는다")
    """
    unknowns = list(draft.get("unknowns", []))
    suspects, ruled_out = [], []
    for item in draft.get("suspects", []):
        ids = [i for i in item.get("evidence_ids", []) if i in seen]
        if ids:
            suspects.append(s.Suspect(cause=item["cause"], confidence=item["confidence"], evidence_ids=ids))
        else:
            unknowns.append(f"{item['cause']} (근거 기록을 찾지 못함)")
    for item in draft.get("ruled_out", []):
        ids = [i for i in item.get("evidence_ids", []) if i in seen]
        if ids:
            ruled_out.append(s.RuledOut(cause=item["cause"], reason=item["reason"], evidence_ids=ids))
        else:
            unknowns.append(f"{item['cause']} 가 아니라는 근거를 찾지 못함")
    return s.AgentReport(agent=NAME, conclusion=draft.get("conclusion") or "결론을 내지 못했다",
                         suspects=suspects, ruled_out=ruled_out, unknowns=unknowns)


# ---- 조사 ----


def system_prompt() -> str:
    return (PROMPTS / "common.md").read_text(encoding="utf-8") + "\n\n" + (PROMPTS / "infra.md").read_text(encoding="utf-8")


def task_prompt(alert: s.Alert, scope: s.Scope, namespace: str) -> str:
    return (
        "장애 알림을 받았다. 인프라 담당으로 조사하라.\n\n"
        f"알림: {alert.model_dump_json()}\n"
        f"조사 범위: {scope.model_dump_json()}\n"
        f"쿠버네티스 namespace: {namespace}\n\n"
        "도구를 불러 조사하고, 근거가 충분하거나 더 볼 것이 없으면 도구를 그만 부르고 '조사 끝'이라고만 답하라."
    )


def tool_message(output: tools.ToolOutput) -> str:
    """도구 결과를 AI 에게 돌려줄 글. 기록 ID 를 그대로 옮길 수 있게 함께 넣는다."""
    return json.dumps(
        {
            "status": output.status,
            "summary": output.summary,
            "records": [{"id": r.id, "at": r.at.isoformat(), "summary": r.summary, "raw": r.raw} for r in output.records],
        },
        ensure_ascii=False,
    )


async def run(
    alert: s.Alert,
    scope: s.Scope,
    write: Write,
    *,
    client: ChatClient | None = None,
    model: str | None = None,
    namespace: str = "otel-demo",
) -> tuple[s.AgentReport, int]:
    """인프라 담당 조사를 한 번 한다. 화면 이벤트는 write 로 보내고 (보고서, 도구 호출 횟수)를 돌려준다.

    OpenAI 호출이 실패해도(네트워크, 키 오류, 한도 초과, 시간 초과) 예외를 올려보내지 않는다.
    올려보내면 조사 전체가 failed 로 끝나 다른 담당 결과까지 버려지기 때문이다.
    대신 unknowns 에 '인프라 AI 호출 실패'를 적은 보고서로 끝내서, 재조사나 원인 불확실 단계가 이어받게 한다.
    """
    write(s.AgentStarted(at=now(), agent=NAME))
    progress = {"calls": 0}
    try:
        report = await _investigate(alert, scope, write, progress, client=client, model=model, namespace=namespace)
    except Exception as error:  # noqa: BLE001  어떤 실패든 이 담당만 '확인 못 함'으로 끝낸다
        log.exception("인프라 AI 호출 실패")
        report = s.AgentReport(
            agent=NAME,
            conclusion="인프라 AI 호출이 실패해 조사를 끝내지 못했다",
            suspects=[],
            ruled_out=[],
            unknowns=[f"인프라 AI 호출 실패 ({type(error).__name__}). 파드 재시작, 노드 CPU·메모리를 확인하지 못함"],
        )
    write(s.AgentDone(at=now(), report=report))  # 실패해도 보낸다. 안 보내면 화면에서 '조사 중'으로 멈춰 있다
    return report, progress["calls"]


async def _investigate(
    alert: s.Alert,
    scope: s.Scope,
    write: Write,
    progress: dict[str, Any],
    *,
    client: ChatClient | None,
    model: str | None,
    namespace: str,
) -> s.AgentReport:
    """도구를 부르며 조사하고 보고서를 만든다. 부른 횟수는 실패해도 알 수 있게 progress 에 바로 적는다."""
    client = client or default_client()
    model = model or os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_prompt()},
        {"role": "user", "content": task_prompt(alert, scope, namespace)},
    ]
    seen: set[str] = set()
    calls = 0

    while calls < MAX_TOOL_CALLS:
        response = await client.create(
            model=model, messages=messages, tools=TOOL_SPECS, parallel_tool_calls=False, temperature=0,
        )
        message = response.choices[0].message
        if not message.tool_calls:
            messages.append({"role": "assistant", "content": message.content or ""})
            break
        call = message.tool_calls[0]  # 한 번에 하나씩 부르게 했다 (parallel_tool_calls=False)
        messages.append({
            "role": "assistant",
            "content": message.content,
            "tool_calls": [{"id": call.id, "type": "function",
                            "function": {"name": call.function.name, "arguments": call.function.arguments}}],
        })
        calls += 1
        progress["calls"] = calls
        call_id = f"{NAME}-{calls}"
        try:
            args = json.loads(call.function.arguments or "{}")
        except json.JSONDecodeError:
            args = {}
        thought = str(args.pop("thought", "") or "다음 기록을 확인한다")
        write(s.ToolCall(at=now(), agent=NAME, call_id=call_id, thought=thought, tool=call.function.name, args=args))
        output = call_tool(call.function.name, args)
        seen.update(r.id for r in output.records)
        write(s.ToolResult(at=now(), agent=NAME, call_id=call_id, summary=output.summary,
                           records=output.records, chart=output.chart))
        messages.append({"role": "tool", "tool_call_id": call.id, "content": tool_message(output)})

    messages.append({"role": "user", "content": "조사를 마쳤다. 보고 형식에 맞춰 보고서를 써라. 기록 ID 는 도구가 돌려준 것만 쓴다."})
    response = await client.create(model=model, messages=messages, response_format=REPORT_FORMAT, temperature=0)
    try:
        draft = json.loads(response.choices[0].message.content or "{}")
    except json.JSONDecodeError:
        draft = {"conclusion": "보고서를 읽지 못했다", "unknowns": ["AI 보고서 형식 오류"]}
    return build_report(draft, seen)

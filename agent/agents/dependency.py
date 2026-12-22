"""의존성 담당 AI (결제, Kafka 큐, DB, 캐시). 조사 루프와 보고 검증.

[팀과 아직 정하지 않아 바꿔 끼울 수 있게 둔 것]
  - LLM: `llm(messages, tools) -> ToolRequest | FinalReport` 모양의 async 함수를 주입한다. 모델, 제공자, API Key,
    함수 호출 방식은 정하지 않았다 (실제 LLM 을 부르는 코드는 이 파일에 없다). messages 는 제공자와 무관한
    {"role": system|user|assistant|tool, "content": 글} 목록이고, tools 는 Toolbox.specs() 다.
  - 그래프 연결: LangGraph 와의 연결은 이 함수(investigate)를 부르는 것뿐이다. 알림, 조사 범위, 재조사 질문은
    인자로 받고, 이벤트는 emit 으로 하나씩 내보내거나 결과의 events 로 한꺼번에 받는다.
  - 조회 Tool: Toolbox 가 정한다 (실시간 또는 녹화 재생은 Toolbox 의 fetchers).

[지키는 규칙] common.md: 도구는 최대 5번, 같은 조건으로 다시 부르지 않는다, 도구가 돌려준 기록 id 만 근거로 쓴다,
  high 는 서로 다른 기록 2개 이상. 재조사 라운드마다 도구 횟수를 새로 센다 (팀 규칙이 없어 가정한 것이다).

[검증 실패는 숨기지 않는다] LLM 이 조회 결과에 없는 근거 id 를 대면
  (1) suspects/ruled_out 의 evidence_ids 에서 뺀다 (지휘관이 근거로 쓰지 못하게),
  (2) 뺐다는 사실을 unknowns 에 FABRICATED_MARK 로 시작하는 줄로 남긴다 (id 와 건수 포함, 채점기가 읽는다),
  (3) 결과의 violations 에도 남긴다. 확신 정도는 low 로 낮춘다.
  유효한 근거가 하나도 남지 않은 항목은 의심/배제 목록에서 빼고 unknowns 로 옮긴다.
  공통 스키마에는 "검증 실패" 칸이 없어서, 이벤트로 채점기까지 가는 자유 문장 칸인 unknowns 를 쓴다 (한계: 문구 약속이다).
"""

import asyncio
import json
import os
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import schemas as s
from agents.toolbox import Toolbox, ToolArgError
from tools import common

AGENT: s.AgentName = "dependency"
MAX_TOOL_CALLS = 5  # common.md
MAX_IDLE_TURNS = 3  # 막힌 요청(중복, 횟수 초과)을 이만큼 받으면 조사를 끝낸다
MAX_ROUNDS = 2
# 허위 근거 id 를 뺐다는 사실을 unknowns 에 남기는 고정 문구. 채점기(eval/grader.py)가 같은 문구를 읽는다.
FABRICATED_MARK = "[검증 실패] 조회 결과에 없는 근거 id"
MAX_RECORDS_TO_LLM = 30
PROMPTS_DIR = Path(__file__).resolve().parents[1] / "prompts"
CONFIDENCE = ("high", "medium", "low")

Message = dict[str, Any]


@dataclass(frozen=True)
class ToolRequest:
    """LLM 이 도구를 부르려 한다."""

    thought: str
    tool: str
    args: dict[str, Any]


@dataclass(frozen=True)
class FinalReport:
    """LLM 이 낸 보고 초안. 검증하기 전이라 모양을 믿지 않고 dict 로 받는다."""

    conclusion: str
    suspects: list[dict[str, Any]] = field(default_factory=list)
    ruled_out: list[dict[str, Any]] = field(default_factory=list)
    unknowns: list[str] = field(default_factory=list)


LLM = Callable[[list[Message], list[dict[str, Any]]], Awaitable["ToolRequest | FinalReport"]]
Emit = Callable[[s.Event], Awaitable[None]]


@dataclass(frozen=True)
class Violation:
    """검증에서 걸린 것. kind: fabricated_evidence, missing_evidence, confidence_downgraded, invalid_report,
    budget_exceeded, llm_error"""

    kind: str
    detail: str


@dataclass(frozen=True)
class Investigation:
    events: list[s.Event]  # AgentStarted 로 시작해 AgentDone 으로 끝난다
    report: s.AgentReport
    violations: list[Violation]
    records: dict[str, s.Record]  # 이 라운드까지 받은 기록. 다음 라운드의 prior_records 로 넘긴다
    tool_calls: int


# ---- 프롬프트 조립 ----


def build_system_prompt(prompts_dir: Path | None = None) -> str:
    """공통 규칙(common.md) 뒤에 의존성 담당 규칙(dependency.md)을 붙인다."""
    folder = prompts_dir or PROMPTS_DIR
    return "\n\n---\n\n".join((folder / name).read_text(encoding="utf-8").strip() for name in ("common.md", "dependency.md"))


def build_user_message(alert: s.Alert, scope: s.Scope, round: int = 0, question: str | None = None) -> str:
    """조사할 알림과 범위를 글로 만든다. 알림의 글자는 바깥에서 온 것이라 한 줄로 줄이고 길이를 제한한다."""
    clean = lambda text: common.clean_text(str(text), 200)  # noqa: E731
    lines = [
        f"알림: 출처 {clean(alert.source)}, 서비스 {clean(alert.service)}, 규칙 {clean(alert.rule)}, 값 {clean(alert.value)}, "
        f"발생 {common.format_time(alert.fired_at)}",
        f"조사 범위: {common.format_time(scope.start)} ~ {common.format_time(scope.end)} (UTC)",
        f"조사 대상: {', '.join(clean(t) for t in scope.targets) or '(지정 없음)'}",
    ]
    if round:
        lines.append(f"재조사 {round}번째. 지휘관의 질문: {clean(question or '')}")
    return "\n".join(lines)


# ---- 보고 검증 ----


def as_text_list(value: Any) -> list[str]:
    return [str(v) for v in value] if isinstance(value, list) else []


def fallback_report(reason: str) -> s.AgentReport:
    return s.AgentReport(agent=AGENT, conclusion="조사를 마치지 못했다", suspects=[], ruled_out=[], unknowns=[reason])


def build_report(raw: FinalReport, known: set[str]) -> tuple[s.AgentReport, list[Violation]]:
    """LLM 의 보고 초안을 AgentReport 로 바꾸며 검증한다. 검증 실패는 지우지 않고 남긴다 (모듈 설명 참고)."""
    violations: list[Violation] = []
    unknowns = as_text_list(raw.unknowns)
    suspects: list[s.Suspect] = []
    ruled_out: list[s.RuledOut] = []

    def evidence_of(item: dict[str, Any]) -> tuple[str, list[str], list[str]]:
        cause = common.clean_text(str(item.get("cause") or "(원인 없음)"), 200)
        ids = [i for i in dict.fromkeys(item.get("evidence_ids") or []) if isinstance(i, str) and i]
        return cause, ids, [i for i in ids if i not in known]

    def fail(kind: str, detail: str, note: str | None = None) -> None:
        violations.append(Violation(kind, detail))
        unknowns.append(common.clean_text(f"[검증 실패] {note or detail}", 300))

    def drop_fabricated(kind: str, cause: str, ids: list[str], fabricated: list[str]) -> list[str]:
        """조회 결과에 없는 id 를 근거 목록에서 빼고, 뺐다는 사실은 unknowns 와 violations 에 남긴다."""
        if fabricated:
            violations.append(Violation("fabricated_evidence", f"{kind} '{cause}' 가 조회 결과에 없는 근거 id 를 댔다: {', '.join(fabricated)}"))
            unknowns.append(common.clean_text(
                f"{FABRICATED_MARK} {len(fabricated)}건: {', '.join(fabricated)} ({kind} '{cause}' 의 근거에서 제외함)", 500))
        return [i for i in ids if i not in fabricated]

    for item in raw.suspects:
        if not isinstance(item, dict):
            fail("invalid_report", "suspects 항목이 객체가 아니다")
            continue
        cause, ids, fabricated = evidence_of(item)
        confidence = item.get("confidence")
        if confidence not in CONFIDENCE:
            violations.append(Violation("invalid_report", f"{cause}: 확신 정도 {confidence!r} 은 high, medium, low 가 아니다 (low 로 처리)"))
            confidence = "low"
        if not ids:
            fail("missing_evidence", f"의심 '{cause}' 에 근거 기록 id 가 없다 (의심 목록에서 빼고 확인하지 못한 것으로 옮김)")
            continue
        ids = drop_fabricated("의심", cause, ids, fabricated)
        if not ids:
            fail("missing_evidence", f"의심 '{cause}' 에 유효한 근거가 남지 않았다 (의심 목록에서 빼고 확인하지 못한 것으로 옮김)")
            continue
        if fabricated:
            if confidence != "low":
                violations.append(Violation("confidence_downgraded", f"{cause}: {confidence} -> low (없는 근거 id 를 댔음)"))
            confidence = "low"
        elif confidence == "high" and len(ids) < 2:
            violations.append(Violation("confidence_downgraded", f"{cause}: high -> medium (서로 다른 기록 {len(ids)}개)"))
            confidence = "medium"
        suspects.append(s.Suspect(cause=cause, confidence=confidence, evidence_ids=ids))

    for item in raw.ruled_out:
        if not isinstance(item, dict):
            fail("invalid_report", "ruled_out 항목이 객체가 아니다")
            continue
        cause, ids, fabricated = evidence_of(item)
        if not ids:
            fail("missing_evidence", f"배제 '{cause}' 에 근거 기록 id 가 없다 (배제 목록에서 빼고 확인하지 못한 것으로 옮김)")
            continue
        ids = drop_fabricated("배제", cause, ids, fabricated)
        if not ids:
            fail("missing_evidence", f"배제 '{cause}' 에 유효한 근거가 남지 않았다 (배제 목록에서 빼고 확인하지 못한 것으로 옮김)")
            continue
        ruled_out.append(s.RuledOut(cause=cause, reason=common.clean_text(str(item.get("reason") or "(이유 없음)"), 300),
                                    evidence_ids=ids))

    conclusion = common.clean_text(str(raw.conclusion or ""), 300)
    if not conclusion:
        violations.append(Violation("invalid_report", "결론이 비어 있다"))
        conclusion = "(결론 없음)"
    return s.AgentReport(agent=AGENT, conclusion=conclusion, suspects=suspects, ruled_out=ruled_out, unknowns=unknowns), violations


# ---- 조사 루프 ----


def now() -> datetime:
    return datetime.now(UTC)


def tool_message(request: ToolRequest, status: str, summary: str, records: Sequence[s.Record], error_kind: str | None) -> str:
    shown = [{"id": r.id, "at": common.format_time(r.at), "summary": r.summary} for r in records[:MAX_RECORDS_TO_LLM]]
    body = {"tool": request.tool, "args": request.args, "status": status, "error_kind": error_kind, "summary": summary,
            "records": shown}
    if len(records) > MAX_RECORDS_TO_LLM:
        body["records_omitted"] = len(records) - MAX_RECORDS_TO_LLM
    return json.dumps(body, ensure_ascii=False)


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
    prompts_dir: Path | None = None,
) -> Investigation:
    """조사를 한 번(한 라운드) 돌린다.

    round 0 은 첫 조사, 1~2 는 지휘관의 질문(question)에 답하는 재조사다. prior_records 는 앞 라운드에서 받은
    기록이다 (그 id 는 근거로 쓸 수 있다). emit 을 주면 이벤트를 만드는 대로 내보낸다.
    LLM 이 실패하거나 규칙을 어겨도 예외 대신 AgentDone 으로 끝나며, 이유는 보고의 unknowns 와 violations 에 남는다.
    """
    if round not in range(MAX_ROUNDS + 1):
        raise ValueError(f"round 는 0~{MAX_ROUNDS} 여야 합니다")
    if round and not (question and question.strip()):
        raise ValueError("재조사에는 지휘관의 질문(question)이 필요합니다")

    events: list[s.Event] = []
    violations: list[Violation] = []
    known = {r.id: r for r in prior_records}
    prefix = f"{AGENT}-" if round == 0 else f"{AGENT}-r{round}-"
    messages: list[Message] = [{"role": "system", "content": build_system_prompt(prompts_dir)},
                               {"role": "user", "content": build_user_message(alert, scope, round, question)}]

    async def put(event: s.Event) -> None:
        events.append(event)
        if emit:
            await emit(event)

    await put(s.AgentStarted(at=clock(), agent=AGENT, round=round))
    calls, idle, seen = 0, 0, set()
    final: FinalReport | None = None
    failure: str | None = None
    while final is None and failure is None:
        try:
            step = await llm(messages, toolbox.specs())
        except Exception as error:  # LLM 쪽 오류(네트워크, 한도 등). 조사 전체를 죽이지 않는다
            violations.append(Violation("llm_error", f"{type(error).__name__}: {common.clean_text(str(error), 150)}"))
            failure = f"LLM 호출에 실패해 조사를 마치지 못했다 ({type(error).__name__})"
            break
        if isinstance(step, FinalReport):
            final = step
            break
        if not isinstance(step, ToolRequest):
            violations.append(Violation("invalid_report", f"LLM 이 도구 요청도 보고도 아닌 값을 돌려줬다 ({type(step).__name__})"))
            failure = "LLM 의 응답 형식이 잘못되어 조사를 마치지 못했다"
            break
        messages.append({"role": "assistant", "content": json.dumps({"thought": step.thought, "tool": step.tool, "args": step.args}, ensure_ascii=False)})

        key = (step.tool, json.dumps(step.args, sort_keys=True, ensure_ascii=False, default=str))
        blocked = None
        if calls >= MAX_TOOL_CALLS:
            blocked = f"도구는 최대 {MAX_TOOL_CALLS}번만 쓸 수 있고 다 썼다. 지금까지의 기록으로 보고서를 내라"
        elif key in seen:
            blocked = "같은 조건으로 이미 호출했다. 다른 조건을 쓰거나 지금까지의 기록으로 보고서를 내라"
        if blocked:
            idle += 1
            messages.append({"role": "tool", "content": json.dumps({"blocked": blocked}, ensure_ascii=False)})
            if idle >= MAX_IDLE_TURNS:
                violations.append(Violation("budget_exceeded", f"막힌 도구 요청을 {idle}번 받아 조사를 끝냈다 (호출 {calls}번)"))
                failure = "도구 호출 규칙(최대 5번, 같은 조건 반복 금지)을 지키지 않아 조사를 마치지 못했다"
            continue

        seen.add(key)
        calls += 1
        call_id = f"{prefix}{calls}"
        await put(s.ToolCall(at=clock(), agent=AGENT, call_id=call_id, thought=step.thought, tool=str(step.tool), args=step.args if isinstance(step.args, dict) else {}))
        try:
            out = await asyncio.to_thread(toolbox.execute, step.tool, step.args, scope)
            result = s.ToolResult(at=clock(), agent=AGENT, call_id=call_id, summary=out.summary, records=out.records, chart=out.chart)
            content = tool_message(step, out.status, out.summary, out.records, out.error_kind)
            known.update((r.id, r) for r in out.records)
        except ToolArgError as error:
            summary = f"도구를 실행하지 못했다 (호출이 잘못됨: {common.clean_text(str(error), 200)})"
            result = s.ToolResult(at=clock(), agent=AGENT, call_id=call_id, summary=summary, records=[])
            content = tool_message(step, "error", summary, [], "args")
        await put(result)
        messages.append({"role": "tool", "content": content})

    if final is not None:
        report, found = build_report(final, set(known))
        violations += found
    else:
        report = fallback_report(failure or "조사를 마치지 못했다")
    await put(s.AgentDone(at=clock(), report=report))
    return Investigation(events, report, violations, known, calls)


# ---- 그래프 연결 (graph.py 가 부른다) ----

LOOKBACK = timedelta(minutes=15)


def enabled() -> bool:
    """진짜 AI 를 쓸지. 키가 없거나 DEPENDENCY_AGENT=fake 이면 graph.py 가 가짜 조사를 쓴다."""
    return bool(os.getenv("OPENAI_API_KEY")) and os.getenv("DEPENDENCY_AGENT", "real") != "fake"


def scope_for(alert: s.Alert, scope: s.Scope) -> s.Scope:
    """router 가 준 조사 범위가 알림 시각을 담지 못하면(지금 router 는 가짜라 예시 시각을 준다)
    알림 시각 기준 15분 전 ~ 1분 뒤로 바꾼다. 맞는 범위면 그대로 쓴다 (서비스 담당과 같은 규칙)."""
    fired = alert.fired_at
    if scope.start <= fired <= scope.end + timedelta(minutes=5):
        return scope
    return s.Scope(start=fired - LOOKBACK, end=fired + timedelta(minutes=1), targets=[alert.service])


async def run(
    alert: s.Alert,
    scope: s.Scope,
    write: Callable[[s.Event], None],
    *,
    llm: LLM | None = None,
    toolbox: Toolbox | None = None,
    round: int = 0,
    question: str | None = None,
    prior_records: Sequence[s.Record] = (),
) -> Investigation:
    """graph.py 에서 부른다. 화면 이벤트는 write 로 보내고 조사 결과(보고, 도구 호출 수, 이벤트)를 돌려준다.

    LLM 은 agents/llm_openai.py (OpenAI 호환 창구), 도구는 Toolbox (쿠버네티스 namespace 는 K8S_NAMESPACE, 기본 otel-demo).
    재조사(round 1~2)는 지휘관의 질문과 앞 라운드까지의 기록(prior_records)을 받는다.
    """
    from agents import llm_openai  # llm_openai 가 이 파일의 모양을 가져다 쓰므로 순환 import 를 피해 여기서 부른다

    async def emit(event: s.Event) -> None:
        write(event)

    return await investigate(
        alert, scope_for(alert, scope), llm or llm_openai.make_llm(),
        toolbox or Toolbox(defaults={"namespace": os.getenv("K8S_NAMESPACE", "otel-demo")}),
        round=round, question=question, prior_records=prior_records, emit=emit,
    )

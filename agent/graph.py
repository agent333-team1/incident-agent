"""조사 순서를 LangGraph 로 이은 뼈대.

    router ─┬─ agent(service)    ─┐
            ├─ agent(dependency) ─┼─ commander ─┬─ retry ─ commander   (최대 2번)
            ├─ agent(infra)      ─┤             ├─ ask ─ wait ─┬─ recover
            └─ extra_check       ─┘             └─ 끝(원인 불확실) ├─ ask (반려되면 1번 더)
                                                              └─ manual

- 진짜 AI 가 없는 단계는 fake.py 의 가짜 내용을 보낸다. 진짜 AI 가 생기면 그 단계의 함수 안만 바꾼다.
  담당 AI 는 `agent` 단계에서 이름(service, dependency, infra)으로 나뉜다.
- 지휘관(commander, retry 의 질문, ask 의 복구안)은 agents/commander.py 의 AI 가 정한다.
  키가 없으면 예전 규칙과 가짜 내용으로 이어 간다. AI 호출이 실패하면 한 번 더 부르고, 그래도 안 되면
  진짜 담당이 조사한 경우 원인 불확실로 넘긴다 (복구안은 준비된 예시를 낸다).
- 단계는 화면에 보낼 이벤트를 emit 으로 내보낸다. main.py 는 그 순서대로 SSE 로 보낸다.
- 승인 대기는 interrupt 로 멈췄다가, 사람이 /approve 로 답하면 그 답으로 이어 간다.
"""

import asyncio
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime, timezone
from operator import add
from typing import Annotated, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send, interrupt

import fake
import schemas as s
from agents import commander as brain
from agents import dependency, infra, service

MAX_RETRIES = 2  # 재조사 최대 횟수 (화면과 같은 규칙)
MAX_ROUNDS = 2  # 복구안을 내는 최대 횟수. 두 번 반려되면 사람에게 넘긴다

WaitApproval = Callable[[int], Awaitable[s.ApprovalRequest]]


class State(TypedDict):
    # 체크포인트에 저장되므로 pydantic 객체 대신 dict 로 둔다
    alert: dict
    scope: dict | None  # router 가 정한 조사 범위 (Scope). 재조사 때 다시 쓴다
    found: bool  # 가짜 조사의 결말. 진짜 AI 를 붙이면 없앤다
    started: float  # 시작한 시각 (time.monotonic)
    reports: Annotated[list[dict], add]  # 담당 AI 보고 (AgentReport)
    retries: Annotated[list[dict], add]  # 재조사 기록 (Retry)
    tool_calls: Annotated[int, add]
    round: int  # 지금 몇 번째 복구안인지
    records: Annotated[list[dict], add]  # 도구와 추가 확인이 돌려준 기록 (Record). 지휘관이 근거를 검사한다
    real: bool  # 지휘관 AI 가 원인을 정했는지. 이때부터 이벤트 시각은 지금 시각이다
    diagnosis: dict | None  # 지휘관 AI 가 정한 원인 (Diagnosis)
    next_retry: dict | None  # 지휘관 AI 가 정한 재조사 {"agent", "question"}
    plans: Annotated[list[dict], add]  # 낸 복구안 (Plan)
    rejected: Annotated[list[dict], add]  # 반려된 복구안 {"title", "reason"}


class AgentInput(TypedDict):
    name: s.AgentName
    found: bool
    started: float
    alert: dict  # 진짜 담당 AI 가 조사할 알림 (Alert)
    scope: dict  # router 가 정한 조사 범위 (Scope)
    question: str | None  # 재조사 때 지휘관이 묻는 질문. 첫 조사에서는 None


async def emit(events: list[s.Event], started: float | None = None) -> None:
    """이벤트를 화면으로 보낸다. started 를 주면 이야기 속 시각에 맞춰, 없으면 일정 간격으로 보낸다."""
    write = get_stream_writer()
    for event in events:
        if started is None:
            await asyncio.sleep(fake.DELAY)
        else:
            await fake.pace(started, event)
        write(event)


def now() -> datetime:
    return datetime.now(timezone.utc)


def records_in(events: list[s.Event]) -> list[dict]:
    """이벤트에 실린 기록을 모은다. RunBook 카드는 과거 사례라 근거가 아니어서 지휘관에게 넘기지 않는다."""
    return [r.model_dump(mode="json") for e in events if isinstance(e, (s.ToolResult, s.ExtraCheckDone))
            for r in e.records if r.source != "runbook"]


def latest(reports: list[s.AgentReport]) -> list[s.AgentReport]:
    """담당마다 가장 최근 보고만 남긴다. 재조사로 답을 받은 예전 질문을 다시 묻지 않기 위해서다."""
    return list({r.agent: r for r in reports}.values())


# ---- 단계 ----


async def router(state: State) -> Command:
    """알림을 보고 심각도와 조사할 담당을 정한다."""
    events = fake.router(s.Alert(**state["alert"]))
    await emit(events, state["started"])
    decision = next(e for e in events if isinstance(e, s.RouterDecision))
    scope = decision.scope.model_dump(mode="json")
    branches = [Send("agent", AgentInput(name=a, found=state["found"], started=state["started"],
                                         alert=state["alert"], scope=scope, question=None))
                for a in decision.agents]
    return Command(goto=[*branches, Send("extra_check", state)], update={"scope": scope})


async def agent(inp: AgentInput) -> dict:
    """담당 AI 한 명. 세 명이 동시에 돈다."""
    if inp["name"] == "infra" and infra.enabled():
        return await run_infra(inp["alert"], inp["scope"])
    if inp["name"] == "service" and service.enabled():
        return await run_service(inp["alert"], inp["scope"])
    if inp["name"] == "dependency" and dependency.enabled():
        return await run_dependency(inp["alert"], inp["scope"])
    events = fake.agent(inp["name"], inp["found"])
    await emit(events, inp["started"])
    done = events[-1]
    assert isinstance(done, s.AgentDone)
    return {"reports": [done.report.model_dump(mode="json")],
            "tool_calls": sum(isinstance(e, s.ToolCall) for e in events), "records": records_in(events)}


async def run_service(alert: dict, scope: dict, **again) -> dict:
    """진짜 서비스 담당을 돌린다. 지휘관이 근거의 시각과 내용을 볼 수 있게 조회한 기록도 함께 넘긴다."""
    write, events = get_stream_writer(), []

    def send(event: s.Event) -> None:
        events.append(event)
        write(event)

    report, calls = await service.run(s.Alert(**alert), s.Scope(**scope), send, **again)
    return {"reports": [report.model_dump(mode="json")], "tool_calls": calls, "records": records_in(events)}


async def run_infra(alert: dict, scope: dict, **again) -> dict:
    """진짜 인프라 담당을 돌린다. 지휘관이 근거의 시각과 내용을 볼 수 있게 조회한 기록도 함께 넘긴다."""
    write, events = get_stream_writer(), []

    def send(event: s.Event) -> None:
        events.append(event)
        write(event)

    report, calls = await infra.run(s.Alert(**alert), s.Scope(**scope), send, **again)
    return {"reports": [report.model_dump(mode="json")], "tool_calls": calls, "records": records_in(events)}


async def run_dependency(alert: dict, scope: dict, **again) -> dict:
    """진짜 의존성 담당을 돌린다. 지휘관이 근거의 시각과 내용을 볼 수 있게 이번 라운드에 조회한 기록도 함께 넘긴다."""
    result = await dependency.run(s.Alert(**alert), s.Scope(**scope), get_stream_writer(), **again)
    return {"reports": [result.report.model_dump(mode="json")], "tool_calls": result.tool_calls,
            "records": records_in(result.events)}


async def extra_check(state: State) -> dict:
    """담당과 별개로 흔한 원인(트래픽 급증 등)을 확인한다."""
    events = fake.extra_check()
    await emit(events, state["started"])
    return {"records": records_in(events)}


async def commander(state: State) -> Command:
    """보고를 모아 원인을 정한다. 근거가 부족하면 재조사하고, 끝내 모르면 사람에게 넘긴다."""
    reports = [s.AgentReport(**r) for r in state["reports"]]
    retries = [s.Retry(**r) for r in state["retries"]]
    if brain.enabled():
        for _ in range(2):  # 시간 초과나 일시 오류가 있어 한 번 더 부른다
            decision = await brain.decide(s.Alert(**state["alert"]), reports, [s.Record(**r) for r in state["records"]],
                                          retries, MAX_RETRIES)
            if decision:
                return await follow(state, decision, retries)
        if any(a.enabled() for a in (service, dependency, infra)):
            # 진짜 담당이 조사했는데 준비된 예시 결론을 내면 안 된다. 담당 보고에 있는 후보를 그대로 사람에게 넘긴다
            failed = brain.Decision("uncertain", candidates=brain.fallback_candidates(reports))
            return await follow(state, failed, retries)
    return await rule(state, reports, retries)


async def follow(state: State, decision: brain.Decision, retries: list[s.Retry]) -> Command:
    """지휘관 AI 의 판단대로 다음 단계로 간다. 판단은 brain.decide 가 이미 검사했다."""
    write = get_stream_writer()
    if decision.kind == "diagnose":
        write(s.AnalysisDone(at=now(), diagnosis=decision.diagnosis, retries=retries))
        return Command(goto="ask", update={"real": True, "diagnosis": decision.diagnosis.model_dump(mode="json")})
    if decision.kind == "retry":
        return Command(goto="retry", update={"next_retry": {"agent": decision.retry_agent,
                                                            "question": decision.question}})
    alert = s.Alert(**state["alert"])
    write(s.CauseUncertain(at=now(), retries=retries, candidates=decision.candidates))
    write(s.ReportReady(at=now(), report=brain.report(alert, None, decision.candidates, "사람에게 넘김", "원인 불확실",
                                                     state["tool_calls"], len(retries))))
    write(s.Finished(at=now(), outcome="uncertain"))
    return Command(goto=END)


async def rule(state: State, reports: list[s.AgentReport], retries: list[s.Retry]) -> Command:
    """지휘관 AI 를 쓰지 않을 때의 규칙. high 의심이 있으면 원인으로 정한다."""
    if any(x.confidence == "high" for r in reports for x in r.suspects):
        await emit([fake.analysis(retries)], state["started"])
        return Command(goto="ask")
    # 다시 물어볼 것(unknowns)이 남은 담당이 있을 때만 재조사한다. 없으면 같은 답만 돌아오므로 바로 원인 불확실로 간다
    if len(retries) < MAX_RETRIES and any(r.unknowns for r in latest(reports)):
        return Command(goto="retry", update={"next_retry": None})
    await emit(fake.uncertain(retries, state["tool_calls"]), state["started"])
    return Command(goto=END)


async def retry(state: State) -> dict:
    """확인하지 못한 것이 남은 담당에게 한 번 더 묻는다. 지휘관 AI 가 정했으면 그 담당에게 그 질문을 한다."""
    reports = [s.AgentReport(**r) for r in state["reports"]]
    ask = state.get("next_retry")
    name = ask["agent"] if ask else next(r.agent for r in reversed(latest(reports)) if r.unknowns)
    round = len(state["retries"]) + 1
    real = {"service": (service, run_service), "infra": (infra, run_infra), "dependency": (dependency, run_dependency)}.get(name)
    if real and real[0].enabled():
        left = next((r.unknowns for r in latest(reports) if r.agent == name), [])
        question = ((ask or {}).get("question") or "").strip() or f"확인하지 못한 것을 다시 봐 주세요: {'; '.join(left)}"
        get_stream_writer()(s.RetryRequested(at=now(), round=round, agent=name, question=question))
        out = await real[1](state["alert"], state["scope"], round=round, question=question,
                            prior_records=[s.Record(**r) for r in state["records"]])
        record = s.Retry(round=round, agent=name, question=question, answer=out["reports"][0]["conclusion"])
        return {**out, "retries": [record.model_dump(mode="json")]}
    events, record = fake.retry(round, name)
    if ask:  # 키가 없어 진짜 담당을 못 쓰면 가짜 담당이 답한다. 질문만 지휘관 AI 의 것으로 바꾼다
        first = events[0]
        assert isinstance(first, s.RetryRequested)
        events[0] = first.model_copy(update={"question": ask["question"], "example": False})
        record = record.model_copy(update={"question": ask["question"]})
    await emit(events, state["started"])
    done = events[-1]
    assert isinstance(done, s.AgentDone)
    return {"reports": [done.report.model_dump(mode="json")], "retries": [record.model_dump(mode="json")]}


async def ask(state: State) -> dict:
    """복구안을 내고 승인을 요청한다. 지휘관 AI 가 원인을 정했으면 복구안도 AI 가 낸다."""
    round = state["round"] + 1
    event = fake.ask_approval(round)
    if state["real"]:
        for _ in range(2):  # 시간 초과나 일시 오류가 있어 한 번 더 부른다
            made = await brain.plan(s.Alert(**state["alert"]), s.Diagnosis(**state["diagnosis"]), state["rejected"])
            if made:
                break
        if made:
            event = s.ApprovalRequested(at=now(), round=round, plan=made[0], other_options=made[1])
        else:  # 복구안을 받지 못하면 준비된 안을 낸다
            event = event.model_copy(update={"at": now()})
        get_stream_writer()(event)
    else:
        await emit([event])
    return {"round": round, "plans": [event.plan.model_dump(mode="json")]}


async def wait(state: State) -> Command:
    """사람의 답을 기다린다. 답이 오면 이 단계를 처음부터 다시 실행하므로 interrupt 앞에서는 아무것도 보내지 않는다."""
    round = state["round"]
    answer = s.ApprovalRequest(**interrupt({"round": round}))
    get_stream_writer()(s.ApprovalDecided(at=now() if state["real"] else fake.t(2.5 + round), round=round,
                                          decision=answer.decision, reason=answer.reason))
    if answer.decision == "approved":
        return Command(goto="recover")
    rejected = {"title": state["plans"][-1]["title"], "reason": answer.reason}
    return Command(goto="ask" if round < MAX_ROUNDS else "manual", update={"rejected": [rejected]})


async def recover(state: State) -> dict:
    """승인된 복구안을 실행하고 지표가 돌아왔는지 확인한다."""
    events = fake.recovered(state["round"], state["tool_calls"], len(state["retries"]))
    if state["real"]:  # 복구 실행과 지표 확인은 아직 가짜다. 실행한 복구안과 보고서만 지휘관 AI 의 것으로 바꾼다
        plan = s.Plan(**state["plans"][-1])
        checked = events[0]
        assert isinstance(checked, s.RecoveryChecked)
        log = [s.ActionLog(at=now(), text="승인 받음"), s.ActionLog(at=now(), text=f"실행: {plan.title}"),
               s.ActionLog(at=now(), text="지표 다시 확인")]
        events = [checked.model_copy(update={"at": now(), "log": log}),
                  s.ReportReady(at=now(), report=final_report(state, plan.title, "주문 실패율 18.6% → 0.2%")),
                  s.Finished(at=now(), outcome="recovered")]
    await emit(events)
    return {}


async def manual(state: State) -> dict:
    """복구안이 모두 반려되어 사람에게 넘긴다."""
    events = fake.manual(state["tool_calls"], len(state["retries"]))
    if state["real"]:
        events = [s.ReportReady(at=now(), report=final_report(state, "수동 대응", "복구안이 두 번 반려됨")),
                  s.Finished(at=now(), outcome="manual")]
    await emit(events)
    return {}


def final_report(state: State, action: str, result: str) -> s.Report:
    return brain.report(s.Alert(**state["alert"]), s.Diagnosis(**state["diagnosis"]), [], action, result,
                        state["tool_calls"], len(state["retries"]))


def build():
    g = StateGraph(State)
    g.add_node("router", router, destinations=("agent", "extra_check"))
    g.add_node("agent", agent)
    g.add_node("extra_check", extra_check)
    g.add_node("commander", commander, destinations=("ask", "retry", END))
    g.add_node("retry", retry)
    g.add_node("ask", ask)
    g.add_node("wait", wait, destinations=("recover", "ask", "manual"))
    g.add_node("recover", recover)
    g.add_node("manual", manual)
    g.add_edge(START, "router")
    g.add_edge(["agent", "extra_check"], "commander")
    g.add_edge("retry", "commander")
    g.add_edge("ask", "wait")
    g.add_edge("recover", END)
    g.add_edge("manual", END)
    return g.compile(checkpointer=InMemorySaver())


workflow = build()


async def run(request: s.StartRequest, wait_approval: WaitApproval) -> AsyncIterator[s.Event]:
    """조사를 돌리며 이벤트를 하나씩 내보낸다. 승인 대기에서 멈추면 wait_approval 로 답을 받아 이어 간다."""
    thread = uuid.uuid4().hex
    config = {"configurable": {"thread_id": thread}}
    data: dict | Command = State(
        alert=(request.alert or fake.ALERT).model_dump(mode="json"), scope=None, found=request.fake == "found",
        started=time.monotonic(), reports=[], retries=[], tool_calls=0, round=0,
        records=[], real=False, diagnosis=None, next_retry=None, plans=[], rejected=[])
    try:
        while True:
            waiting = None
            async for mode, chunk in workflow.astream(data, config, stream_mode=["custom", "updates"]):
                if mode == "custom":
                    yield chunk
                elif "__interrupt__" in chunk:
                    waiting = chunk["__interrupt__"][0].value["round"]
            if waiting is None:
                return
            answer = await wait_approval(waiting)
            data = Command(resume=answer.model_dump())
    finally:
        await workflow.checkpointer.adelete_thread(thread)

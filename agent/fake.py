"""[임시 파일] 화면 연결 테스트용 가짜 조사. 진짜 AI 를 붙이면 삭제한다.

- 하는 일: 미리 써 둔 조사 과정을 차례로 보낸다. 쇼핑몰에 연결하지 않고 AI 도 부르지 않는다.
- 쓰는 이유: AI 가 완성되기 전에 화면(D)과 창구(A)를 먼저 연결해 보기 위해서다.
- 진짜 장애와 관계없다: 장애를 내고 녹화하고 정답지를 쓰는 일은 B 담당이다.
  여기 나오는 결제 실패와 수치는 모두 지어낸 예시이므로 조사나 채점에 쓰지 않는다.
- 삭제할 때: main.py 의 fake.run 을 LangGraph 실행으로 바꾸고,
  schemas.py 의 StartRequest.fake 도 함께 지운다.
"""

import asyncio
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime, timedelta

import schemas as s

DELAY = float(os.getenv("FAKE_DELAY", "0.9"))  # 이벤트 사이 간격(초)
BASE = datetime.fromisoformat("2026-12-17T14:07:00+09:00")  # 알림이 온 시각
WaitApproval = Callable[[int], Awaitable[s.ApprovalRequest]]

ALERT = s.Alert(source="prometheus", service="checkout", rule="주문 실패율 > 5%", value="18.6%", fired_at=BASE)


def t(minutes: float) -> datetime:
    return BASE + timedelta(minutes=minutes)


def rec(id: str, source: str, at: float, summary: str, **raw) -> s.Record:
    return s.Record(id=id, source=source, at=t(at), summary=summary, raw=raw)


ERR = rec("trace-checkout-1406-01", "jaeger", -1, "실패한 주문은 모두 payment 호출에서 멈춤",
          service="checkout", failed_span="payment/charge", failed=47, total=47)
PAY = rec("metric-payment-err-1405", "prometheus", -2, "payment 실패율 0% → 51%",
          service="payment", metric="error_rate_pct", value=51.0)
PAYLOG = rec("log-payment-1405-03", "opensearch", -1.9, 'payment 로그에 "결제 요청 실패" 반복',
             service="payment", severity="ERROR", count=212)
KAFKA = rec("metric-kafka-lag-1407", "prometheus", 0, "Kafka에 쌓인 주문 0~3건, 평소 범위", topic="orders", lag=2)
POD = rec("k8s-recommendation-1402", "kubernetes", -5, "recommendation 파드 1회 재시작",
          pod="recommendation", restarts=1, reason="OOMKilled")
CPU = rec("metric-node-cpu-1407", "prometheus", 0, "CPU 34%, 메모리 41%", cpu_pct=34, memory_pct=41)
TRAFFIC = rec("metric-traffic-1407", "prometheus", 0, "요청량 평소 범위", rps=12.4)


def step(agent, n, at, thought, tool, args, summary, records, chart=None):
    call_id = f"{agent}-{n}"
    return (
        s.ToolCall(at=t(at), agent=agent, call_id=call_id, thought=thought, tool=tool, args=args),
        s.ToolResult(at=t(at + 0.1), agent=agent, call_id=call_id, summary=summary, records=records, chart=chart),
    )


def investigation(alert: s.Alert, found: bool) -> list[s.Event]:
    svc = step("service", 1, 0.2, "어느 단계에서 주문이 실패하는지 먼저 본다", "get_traces",
               {"service": "checkout", "status": "error"}, ERR.summary, [ERR],
               s.RatioChart(parts=[s.RatioPart(label="payment 호출 실패", pct=100)]))
    kafka = step("dependency", 1, 0.2, "주문 전달이 밀렸는지 본다", "get_metrics",
                 {"target": "kafka", "metric": "consumer_lag"}, KAFKA.summary, [KAFKA],
                 s.SparkChart(label="쌓인 주문", points=[1, 0, 2, 3, 1, 2, 0, 2]))
    pay = step("dependency", 2, 0.6, "주문이 쓰는 결제의 실패율을 본다", "get_metrics",
               {"target": "payment", "metric": "error_rate"},
               PAY.summary if found else "14:00~14:07 구간 기록 없음", [PAY] if found else [],
               s.SparkChart(label="payment 실패율(%)", points=[0, 0, 0, 0, 22, 48, 51, 51]) if found else None)
    log = step("dependency", 3, 1.0, "실패 이유가 로그에 남았는지 본다", "get_logs",
               {"service": "payment", "severity": "ERROR"},
               PAYLOG.summary if found else "payment 로그가 비어 있음", [PAYLOG] if found else [],
               s.LogChart(lines=["14:05:06 ERROR charge failed", "14:05:07 ERROR charge failed"]) if found else None)
    pod = step("infra", 1, 0.2, "최근 재시작한 프로그램이 있는지 본다", "get_pod_events",
               {"namespace": "otel-demo"}, POD.summary, [POD])
    cpu = step("infra", 2, 0.6, "서버 자원이 부족한지 본다", "get_metrics",
               {"target": "node", "metric": "cpu,memory"}, CPU.summary, [CPU],
               s.GaugeChart(label="메모리", value=41, warn=85))

    def done(at, agent, conclusion, suspects=(), ruled_out=(), unknowns=()):
        return s.AgentDone(at=t(at), report=s.AgentReport(
            agent=agent, conclusion=conclusion, suspects=list(suspects),
            ruled_out=list(ruled_out), unknowns=list(unknowns)))

    events: list[s.Event] = [
        s.AlertReceived(at=t(0), alert=alert),
        s.RouterDecision(
            at=t(0.1), severity="P1", route="investigate", agents=["service", "dependency", "infra"],
            scope=s.Scope(start=t(-30), end=t(0), targets=["checkout", "payment", "kafka"]),
            thought="주문이 실패해 손님에게 바로 영향이 있다. 원인이 어디인지 아직 몰라 세 담당 모두에게 보낸다.",
            similar_incidents=[s.PastIncident(
                id="past-001", title="결제 응답 지연", symptom="주문 시간 급증", cause="결제 회사 쪽 지연",
                fix="우회 경로로 전환")]),
        *(s.AgentStarted(at=t(0.15), agent=a) for a in ("service", "dependency", "infra")),
        svc[0], kafka[0], pod[0], svc[1], pod[1], kafka[1],
        s.ExtraCheckStarted(at=t(0.5), check_id="traffic", title="트래픽 급증"),
        pay[0], cpu[0], cpu[1], pay[1], log[0],
        s.ExtraCheckDone(at=t(0.9), check_id="traffic", summary=TRAFFIC.summary, records=[TRAFFIC]),
        done(1.0, "service", "주문 실패는 모두 payment 호출에서 난다",
             [s.Suspect(cause="payment가 결제 요청을 실패시킴", confidence="medium", evidence_ids=[ERR.id])],
             unknowns=["payment 안에서 실패하는 이유"]),
        log[1],
        done(1.2, "infra", "서버 자원은 충분하고, 재시작은 주문과 관련이 없다",
             ruled_out=[s.RuledOut(cause="서버 자원 부족", reason="CPU와 메모리 모두 여유가 있다", evidence_ids=[CPU.id])]),
    ]
    if found:
        events.append(done(1.3, "dependency", "14:05부터 payment 실패율이 51%로 올랐다",
                           [s.Suspect(cause="payment 자체 오류", confidence="high", evidence_ids=[PAY.id, PAYLOG.id])],
                           [s.RuledOut(cause="Kafka 밀림", reason="쌓인 주문이 평소 범위다", evidence_ids=[KAFKA.id])]))
    else:
        events.append(done(1.3, "dependency", "payment 기록이 비어 있어 확인하지 못했다",
                           ruled_out=[s.RuledOut(cause="Kafka 밀림", reason="쌓인 주문이 평소 범위다",
                                                 evidence_ids=[KAFKA.id])],
                           unknowns=["14:00~14:07 payment 실패율", "payment 로그"]))
    return sorted(events, key=lambda e: e.at)  # 세 담당이 동시에 움직이는 것처럼 섞는다


RULED_OUT = [
    s.RuledOutBy(cause="recommendation 재시작", reason="주문 과정에서 쓰지 않는 프로그램이고, 실패한 주문에도 나오지 않는다",
                 evidence_ids=[POD.id, ERR.id], found_by="infra"),
    s.RuledOutBy(cause="Kafka 밀림", reason="쌓인 주문이 평소 범위다", evidence_ids=[KAFKA.id], found_by="dependency"),
    s.RuledOutBy(cause="트래픽 급증", reason="요청량이 평소 범위다", evidence_ids=[TRAFFIC.id], found_by="extra"),
]
TIMELINE = [
    s.TimelineItem(at=t(-5), text="recommendation 재시작", role="unrelated", evidence_id=POD.id),
    s.TimelineItem(at=t(-2), text="payment 실패율 51%", role="cause", evidence_id=PAY.id),
    s.TimelineItem(at=t(0), text="주문 실패율 알림", role="symptom"),
]
DIAGNOSIS = s.Diagnosis(
    cause="payment가 결제 요청의 절반을 실패시켜 주문이 함께 실패했다", target="payment", confidence="high",
    evidence_ids=[PAY.id, PAYLOG.id, ERR.id],
    chain=["payment 실패율 51%", "결제 호출 실패", "주문 실패"], timeline=TIMELINE, ruled_out=RULED_OUT,
    checks=[s.Check(name=n, passed=True) for n in
            ("원인에 근거 2개 이상", "시간 순서가 맞음", "함정 후보를 근거로 뺌", "근거 기록 ID가 실제로 있음")])
PLANS = {
    1: s.Plan(title="payment를 마지막 정상 설정으로 되돌리기", effect="결제 실패가 멈추고 주문이 정상으로 돌아옴",
              risk="되돌리는 동안 몇 초간 결제가 끊길 수 있음", undo="지금 설정을 저장해 두고 다시 적용",
              reason="실패가 payment 안에서만 나고 다른 프로그램은 정상이다"),
    2: s.Plan(title="결제를 잠시 멈추고 주문 대기로 받기", effect="주문 실패 대신 대기로 쌓아 손님이 다시 주문하지 않아도 됨",
              risk="복구될 때까지 결제가 늦어짐", undo="대기 기능을 끄면 바로 원래대로 돌아감",
              reason="반려 사유를 반영해 payment 설정을 건드리지 않는 방법을 골랐다"),
}


async def run(request: s.StartRequest, wait_approval: WaitApproval) -> AsyncIterator[s.Event]:
    """이벤트를 차례로 내보낸다. LangGraph 로 바꿀 때 이 함수만 갈아 끼운다."""
    found = request.fake == "found"
    tool_calls = 0
    for e in investigation(request.alert or ALERT, found):
        await asyncio.sleep(DELAY)
        tool_calls += isinstance(e, s.ToolCall)
        yield e

    if not found:
        asks = [("14:00 이전 payment 실패율 기록은 있나?", "해당 기록 없음"),
                ("checkout 쪽에 결제 오류 내용이 남아 있나?", "오류 코드만 있고 이유는 없음")]
        retries = []
        for i, (question, answer) in enumerate(asks, 1):
            await asyncio.sleep(DELAY)
            yield s.RetryRequested(at=t(1.5 + i), round=i, agent="dependency", question=question)
            yield s.AgentStarted(at=t(1.5 + i), agent="dependency", round=i)
            await asyncio.sleep(DELAY)
            yield s.AgentDone(at=t(1.9 + i), report=s.AgentReport(
                agent="dependency", conclusion=answer, suspects=[], ruled_out=[], unknowns=["payment 실패 이유"]))
            retries.append(s.Retry(round=i, agent="dependency", question=question, answer=answer))
        yield s.CauseUncertain(at=t(4), retries=retries, candidates=[
            s.Candidate(cause="payment 오류", support="실패한 주문이 모두 payment 호출에서 멈춤",
                        against="payment 실패율과 로그 기록이 비어 있음", ruled_out=False),
            s.Candidate(cause="recommendation 재시작", support="알림 5분 전에 재시작함",
                        against="주문 과정에서 쓰지 않음", ruled_out=True)])
        yield s.ReportReady(at=t(4.2), report=report(None, "사람에게 넘김", "원인 불확실", tool_calls, 2))
        yield s.Finished(at=t(4.2), outcome="uncertain")
        return

    await asyncio.sleep(DELAY)
    yield s.AnalysisDone(at=t(1.6), diagnosis=DIAGNOSIS, retries=[])

    for round, plan in PLANS.items():
        yield s.ApprovalRequested(at=t(1.8 + round), round=round, plan=plan,
                                  other_options=["payment 재시작", "결제 잠시 멈추기"] if round == 1 else [])
        answer = await wait_approval(round)
        yield s.ApprovalDecided(at=t(2.5 + round), round=round, decision=answer.decision, reason=answer.reason)
        if answer.decision == "approved":
            break
    else:
        yield s.ReportReady(at=t(5), report=report(DIAGNOSIS.cause, "수동 대응", "복구안이 두 번 반려됨", tool_calls, 0))
        yield s.Finished(at=t(5), outcome="manual")
        return

    await asyncio.sleep(DELAY * 2)
    yield s.RecoveryChecked(
        at=t(10), recovered=True,
        log=[s.ActionLog(at=t(2.5 + round), text="승인 받음"), s.ActionLog(at=t(5.1), text=f"실행: {plan.title}"),
             s.ActionLog(at=t(10), text="지표 다시 확인")],
        metrics=[s.MetricChange(name="주문 실패율", unit="%", before=18.6, after=0.2, limit=5,
                                points=[18.2, 18.9, 18.5, 18.6, 9.4, 3.1, 0.6, 0.2], applied_index=3)])
    await asyncio.sleep(DELAY)
    yield s.ReportReady(at=t(11), report=report(DIAGNOSIS.cause, plan.title, "주문 실패율 18.6% → 0.2%", tool_calls, 0))
    yield s.Finished(at=t(11), outcome="recovered")


def report(cause: str | None, action: str, result: str, tool_calls: int, retries: int) -> s.Report:
    return s.Report(
        title="주문 실패율 급증",
        summary=f"14:07 주문 실패율 알림이 왔다. {cause or '기록이 부족해 원인을 정하지 못했다'}. 조치: {action}.",
        timeline=TIMELINE if cause else [x for x in TIMELINE if x.role != "cause"], cause=cause,
        evidence_ids=DIAGNOSIS.evidence_ids if cause else [ERR.id],
        ruled_out=RULED_OUT, action=action, result=result, tool_calls=tool_calls, retries=retries)

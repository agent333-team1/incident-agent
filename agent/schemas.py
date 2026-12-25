"""화면과 에이전트가 함께 쓰는 데이터 모양. 설명은 docs/events.md 에 있다."""

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

AgentName = Literal["service", "dependency", "infra"]
FoundBy = Literal["service", "dependency", "infra", "extra"]  # extra = 추가 확인
Confidence = Literal["high", "medium", "low"]
Severity = Literal["P1", "P2", "P3", "P4"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")  # 칸 이름 오타를 바로 잡아낸다


# ---- 조회 결과 ----


class Record(Model):
    """도구가 돌려준 기록 하나. 모든 근거는 이 id 로 가리킨다."""

    id: str
    source: str = Field(examples=["prometheus", "jaeger", "opensearch", "kubernetes"])
    at: datetime
    summary: str
    raw: dict[str, Any] = {}


class RatioPart(Model):
    label: str
    pct: float


class RatioChart(Model):
    kind: Literal["ratio"] = "ratio"
    parts: list[RatioPart]


class GaugeChart(Model):
    kind: Literal["gauge"] = "gauge"
    label: str
    value: float
    warn: float


class LogChart(Model):
    kind: Literal["log"] = "log"
    lines: list[str]


class SparkChart(Model):
    kind: Literal["spark"] = "spark"
    label: str
    points: list[float]


class DeployChart(Model):
    kind: Literal["deploy"] = "deploy"
    label: str
    at: datetime


Chart = Annotated[
    RatioChart | GaugeChart | LogChart | SparkChart | DeployChart, Field(discriminator="kind")
]


# ---- 담당 AI 의 보고 ----


class Suspect(Model):
    cause: str
    confidence: Confidence
    evidence_ids: list[str] = Field(min_length=1)


class RuledOut(Model):
    cause: str
    reason: str
    evidence_ids: list[str] = Field(min_length=1)


class AgentReport(Model):
    """담당 AI 3명이 지휘관에게 내는 보고. 세 명이 같은 모양을 쓴다."""

    agent: AgentName
    conclusion: str = Field(description="한 줄 결론")
    suspects: list[Suspect] = Field(description="의심되는 원인. 없으면 빈 목록")
    ruled_out: list[RuledOut] = Field(description="확인해 보니 아니었던 원인")
    unknowns: list[str] = Field(description="확인하지 못한 것")


# ---- 지휘관의 결과 ----


class TimelineItem(Model):
    at: datetime
    text: str
    role: Literal["cause", "symptom", "unrelated", "action"]
    evidence_id: str | None = None


class RuledOutBy(RuledOut):
    found_by: FoundBy


class Check(Model):
    name: str
    passed: bool


class Diagnosis(Model):
    cause: str
    target: str = Field(description="원인이 된 프로그램 이름. 채점할 때 정답과 비교한다", examples=["payment"])
    confidence: Confidence
    evidence_ids: list[str] = Field(min_length=1)
    chain: list[str] = Field(description="원인에서 증상까지 이어지는 순서")
    timeline: list[TimelineItem]
    ruled_out: list[RuledOutBy]
    checks: list[Check]


class Candidate(Model):
    cause: str
    support: str = Field(description="맞다는 근거")
    against: str = Field(description="부족하거나 반대인 근거")
    ruled_out: bool


class Retry(Model):
    round: int = Field(ge=1, le=2)
    agent: AgentName
    question: str
    answer: str


class Plan(Model):
    title: str
    effect: str
    risk: str
    undo: str
    reason: str = Field(description="이 방안을 고른 이유")


class ActionLog(Model):
    at: datetime
    text: str


class MetricChange(Model):
    name: str
    unit: str
    before: float
    after: float
    limit: float = Field(description="이 값 이하면 정상")
    points: list[float] = Field(default=[], description="복구 전후 그래프")
    applied_index: int | None = Field(default=None, description="points 에서 조치를 실행한 위치")


class Report(Model):
    title: str
    summary: str
    timeline: list[TimelineItem]
    cause: str | None = Field(description="원인 불확실이면 null")
    evidence_ids: list[str]
    ruled_out: list[RuledOutBy]
    action: str
    result: str
    tool_calls: int
    retries: int


# ---- 이벤트 ----


class Alert(Model):
    source: str
    service: str
    rule: str
    value: str
    fired_at: datetime


class Event(Model):
    seq: int = 0  # 보낼 때 서버가 채운다
    run_id: str = ""
    at: datetime
    example: bool = Field(default=False, description="실제 조사 결과가 아니라 미리 써 둔 예시인지 (fake.py). 화면에 표시한다")


class AlertReceived(Event):
    type: Literal["alert_received"] = "alert_received"
    alert: Alert


class PastIncident(Model):
    id: str
    title: str
    symptom: str
    cause: str
    fix: str


class Scope(Model):
    start: datetime
    end: datetime
    targets: list[str]


class RouterDecision(Event):
    type: Literal["router_decision"] = "router_decision"
    severity: Severity
    route: Literal["investigate", "memo_only"]
    agents: list[AgentName]
    scope: Scope
    thought: str
    similar_incidents: list[PastIncident] = []


class AgentStarted(Event):
    type: Literal["agent_started"] = "agent_started"
    agent: AgentName
    round: int = Field(default=0, description="0 = 첫 조사, 1~2 = 재조사")


class ToolCall(Event):
    type: Literal["tool_call"] = "tool_call"
    agent: AgentName
    call_id: str
    thought: str
    tool: str
    args: dict[str, Any]


class ToolResult(Event):
    type: Literal["tool_result"] = "tool_result"
    agent: AgentName
    call_id: str
    summary: str
    records: list[Record]
    chart: Chart | None = None


class AgentDone(Event):
    type: Literal["agent_done"] = "agent_done"
    report: AgentReport


class ExtraCheckStarted(Event):
    type: Literal["extra_check_started"] = "extra_check_started"
    check_id: str
    title: str


class ExtraCheckDone(Event):
    type: Literal["extra_check_done"] = "extra_check_done"
    check_id: str
    summary: str
    records: list[Record]


class RetryRequested(Event):
    type: Literal["retry_requested"] = "retry_requested"
    round: int = Field(ge=1, le=2)
    agent: AgentName
    question: str


class AnalysisDone(Event):
    type: Literal["analysis_done"] = "analysis_done"
    diagnosis: Diagnosis
    retries: list[Retry]


class CauseUncertain(Event):
    type: Literal["cause_uncertain"] = "cause_uncertain"
    candidates: list[Candidate]
    retries: list[Retry]


class ApprovalRequested(Event):
    type: Literal["approval_requested"] = "approval_requested"
    round: Literal[1, 2]
    plan: Plan
    other_options: list[str] = []


class ApprovalDecided(Event):
    type: Literal["approval_decided"] = "approval_decided"
    round: Literal[1, 2]
    decision: Literal["approved", "rejected"]
    reason: str


class RecoveryChecked(Event):
    type: Literal["recovery_checked"] = "recovery_checked"
    recovered: bool
    log: list[ActionLog]
    metrics: list[MetricChange]


class ReportReady(Event):
    type: Literal["report_ready"] = "report_ready"
    report: Report


class Finished(Event):
    type: Literal["finished"] = "finished"
    outcome: Literal["recovered", "manual", "uncertain", "failed"]
    message: str = ""


AnyEvent = Annotated[
    AlertReceived | RouterDecision | AgentStarted | ToolCall | ToolResult | AgentDone
    | ExtraCheckStarted | ExtraCheckDone | RetryRequested | AnalysisDone | CauseUncertain
    | ApprovalRequested | ApprovalDecided | RecoveryChecked | ReportReady | Finished,
    Field(discriminator="type"),
]
event_adapter = TypeAdapter(AnyEvent)


# ---- 창구에서 주고받는 것 ----


class StartRequest(Model):
    alert: Alert | None = Field(default=None, description="비우면 예시 알림을 쓴다")
    fake: Literal["found", "uncertain"] = Field(
        default="found", description="가짜 조사의 결말. 진짜 AI 를 붙이면 없앤다"
    )


class StartResponse(Model):
    run_id: str
    status_url: str


class ApprovalRequest(Model):
    round: Literal[1, 2]
    decision: Literal["approved", "rejected"]
    reason: str = ""

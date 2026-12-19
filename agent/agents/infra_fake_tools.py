"""[임시 파일] 인프라 담당 AI 가 쓰는 가짜 조회 도구. C 의 진짜 도구가 나오면 이 파일을 지운다.

- 하는 일: 진짜 도구와 같은 이름, 같은 인자, 같은 결과 모양(ToolOutput)으로 미리 써 둔 기록을 돌려준다.
  쿠버네티스나 Prometheus 에 연결하지 않는다.
- 쓰는 이유: 진짜 도구가 나오기 전에 AI 의 조사 반복(생각 → 도구 → 결과)과 보고 모양을 먼저 맞춰 보기 위해서다.
- 기록 내용: fake.py 의 이야기(14:07 주문 실패율 알림)에 맞춰 지어낸 것이다. 지휘관의 가짜 결과가 가리키는
  기록 ID(k8s-recommendation-1402, metric-node-cpu-1407)도 그대로 쓴다. 조사나 채점에 쓰지 않는다.
- 결과 모양: C 의 tools/common.py(PR #4) 의 ToolOutput 과 같은 칸을 쓴다. PR #4 가 합쳐지면 그것으로 바꾼다.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal

import schemas as s

Status = Literal["ok", "empty", "error"]

BASE = datetime.fromisoformat("2026-12-17T14:07:00+09:00")  # fake.py 의 알림 시각


def t(minutes: float) -> datetime:
    return BASE + timedelta(minutes=minutes)


@dataclass(frozen=True)
class ToolOutput:
    """tools/common.ToolOutput 과 같은 모양. empty 는 '확인하지 못함', error 는 '조회 자체를 못 함'이다."""

    status: Status
    summary: str
    records: list[s.Record] = field(default_factory=list)
    chart: s.Chart | None = None
    error_kind: str | None = None


# ---- 가짜 기록 ----

# 쿠버네티스 이벤트 (재시작, 종료)
POD_EVENTS = [
    s.Record(
        id="k8s-recommendation-1402", source="kubernetes", at=t(-5),
        summary="recommendation 파드 1회 재시작 (OOMKilled)",
        raw={"namespace": "otel-demo", "pod": "recommendation", "restarts": 1, "reason": "OOMKilled",
             "memory_limit": "500Mi"},
    ),
]

# 지표: (target, name, metric) → (기록 ID, 단위, 한도, 10분 간격 점들 [-30분 ... 0분])
METRICS: dict[tuple[str, str, str], tuple[str, str, float, list[float]]] = {
    ("node", "*", "cpu"): ("metric-node-cpu-1407", "%", 100, [31, 33, 32, 34]),
    ("node", "*", "memory"): ("metric-node-cpu-1407", "%", 100, [40, 41, 40, 41]),
    ("pod", "recommendation", "memory"): ("metric-pod-recommendation-mem-1402", "Mi", 500, [310, 380, 495, 220]),
    ("pod", "recommendation", "cpu"): ("metric-pod-recommendation-cpu-1407", "%", 100, [12, 14, 15, 9]),
    ("pod", "payment", "memory"): ("metric-pod-payment-mem-1407", "Mi", 500, [180, 182, 181, 183]),
    ("pod", "payment", "cpu"): ("metric-pod-payment-cpu-1407", "%", 100, [8, 9, 8, 9]),
    ("pod", "checkout", "memory"): ("metric-pod-checkout-mem-1407", "Mi", 500, [150, 151, 150, 152]),
    ("pod", "checkout", "cpu"): ("metric-pod-checkout-cpu-1407", "%", 100, [10, 11, 10, 12]),
}


def _check_range(start: datetime, end: datetime) -> None:
    if start.tzinfo is None or end.tzinfo is None:
        raise ValueError("시간대가 없는 시각입니다. +09:00 같은 시간대를 붙여 주세요")
    if start >= end:
        raise ValueError("시작 시각이 끝 시각보다 앞이어야 합니다")


# ---- 도구 ----


def get_pod_events(namespace: str, start: datetime, end: datetime, pod: str | None = None) -> ToolOutput:
    """파드 재시작, 종료 이유, 쿠버네티스 이벤트를 시간 범위 안에서 조회한다. pod 를 비우면 전체."""
    _check_range(start, end)
    found = [
        r for r in POD_EVENTS
        if r.raw["namespace"] == namespace and start <= r.at < end and (not pod or r.raw["pod"] == pod)
    ]
    where = f"{namespace}/{pod}" if pod else namespace
    if not found:
        return ToolOutput(
            status="empty",
            summary=f"{where} 에서 재시작·종료 기록 0건. 조회는 됐지만 기록이 없다 (정상이라는 뜻은 아니다)",
        )
    lines = ", ".join(f"{r.raw['pod']} {r.raw['restarts']}회 재시작({r.raw['reason']})" for r in found)
    return ToolOutput(status="ok", summary=f"{where} 재시작 {len(found)}건: {lines}", records=found)


def get_metrics(target: str, name: str, metric: str, start: datetime, end: datetime) -> ToolOutput:
    """파드 또는 노드의 CPU·메모리 추세를 조회한다. target 은 pod 또는 node, metric 은 cpu 또는 memory."""
    _check_range(start, end)
    if target not in ("pod", "node"):
        raise ValueError("target 은 pod 또는 node 여야 합니다")
    if metric not in ("cpu", "memory"):
        raise ValueError("metric 은 cpu 또는 memory 여야 합니다")
    key = (target, "*" if target == "node" else name, metric)
    if key not in METRICS:
        return ToolOutput(status="empty", summary=f"{target} {name} 의 {metric} 지표 0건. 확인하지 못했다")
    record_id, unit, limit, points = METRICS[key]
    label = "노드" if target == "node" else f"{name} 파드"
    peak = max(points)
    summary = f"{label} {metric} {points[0]:g}{unit} → {points[-1]:g}{unit}, 최고 {peak:g}{unit} (한도 {limit:g}{unit})"
    record = s.Record(
        id=record_id, source="prometheus", at=t(-5) if peak >= limit * 0.95 else t(0), summary=summary,
        raw={"target": target, "name": name, "metric": metric, "unit": unit, "limit": limit, "points": points},
    )
    chart = (
        s.GaugeChart(label=f"{label} {metric}", value=points[-1], warn=85)
        if unit == "%"
        else s.SparkChart(label=f"{label} {metric}({unit})", points=points)
    )
    return ToolOutput(status="ok", summary=summary, records=[record], chart=chart)

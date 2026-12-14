# 에이전트 이벤트 스키마 (초안)

UI(`web/`)와 에이전트(`agent/`)가 주고받는 이벤트 형식입니다. UI는 먼저 mock 데이터로 이 이벤트를 재생하고, 나중에 에이전트의 SSE 스트림으로 바꿉니다.
형식을 바꿀 때는 `web/` 과 `agent/` 를 같은 PR에서 함께 고칩니다.

> 초안입니다. 개발하면서 바뀔 수 있습니다.

## 공통

```json
{ "type": "<이벤트 이름>", "incident_id": "INC-001", "at": "02:13:05", "...": "이벤트별 필드" }
```

## 흐름과 이벤트

| 단계 | 이벤트 | 설명 |
|---|---|---|
| ① 알림 | `alert_received` | 웹훅으로 알림 도착 |
| ② Router | `router_decision` | 분류 LLM이 심각도·담당·범위를 정함 |
| ② 조사 | `agent_started` / `tool_call` / `tool_result` / `agent_done` | 담당별 ReAct 반복 |
| ② 추가 확인 | `extra_check_started` | 범위 밖 원인 추가 조사 |
| ③ 분석 | `analysis_done` / `retry_requested` / `cause_uncertain` | 원인 확정, 재조사(최대 2회), 원인 불확실 |
| ④ 승인 | `approval_requested` / `approval_decided` | LangGraph `interrupt` 에서 멈춤 |
| ⑤ 복구 확인 | `recovery_checked` | 복구 후 데이터로 지표 재확인 |
| ⑥ 보고서 | `report_ready` | 초안 완성, 사람이 확정 |

## Router

Router는 **도구를 쓰지 않는 분류 LLM**입니다. 조사는 하지 않고 "누구에게 보낼지, 어디까지 볼지"만 정합니다. 출력은 구조화된 JSON 하나입니다.

```json
{
  "type": "router_decision",
  "incident_id": "INC-001",
  "at": "02:13:08",
  "input_summary": "주문 API 5xx 급증 (HTTP 5xx 비율 > 5%)",
  "similar_incident_ids": ["past-001", "past-002"],
  "thought": "5xx 비율이 기준을 넘었고 주문 경로라 사용자 영향이 크다. ...",
  "severity": "P1",
  "route": "investigate",
  "agents": ["app", "db", "infra"],
  "scope": {
    "from": "01:43",
    "to": "02:13",
    "targets": ["주문 API", "db-1", "결제 API"]
  }
}
```

| 필드 | 값 |
|---|---|
| `severity` | `P1` ~ `P4` |
| `route` | `investigate` (조사 시작) / `memo_only` (기록·메모만, P3·P4) |
| `agents` | `app`, `db`, `infra` 중 선택 |

규칙
- **P1·P2는 항상 세 담당 모두 조사**합니다. 코드에서 강제하고, Router가 담당을 빼면 보정합니다. 담당을 줄이는 판단은 P3·P4에서만 허용합니다.
- Router가 놓친 영역은 Supervisor가 "추가 확인"(`extra_check_started`)으로 보완합니다.
- Router 출력은 스키마로 검증하고, 형식이 틀리면 한 번 재시도한 뒤 P1로 간주해 세 담당 모두 조사합니다.

## 담당 에이전트 (ReAct)

```json
{ "type": "tool_call", "agent": "db", "thought": "디스크부터 본다",
  "tool": "get_metrics", "args": { "host": "db-1", "metric": "disk" } }

{ "type": "tool_result", "agent": "db", "record_id": "metric-db1-0210",
  "summary": "02:10 디스크 99.8%" }
```

- 근거는 반드시 실제 **기록 ID**(`record_id`)로 남깁니다. 존재하지 않는 ID는 코드로 걸러냅니다.
- 담당별 도구 호출은 최대 5번입니다.

## 승인

```json
{ "type": "approval_requested", "round": 1, "plan": { "title": "...", "effect": "...", "risk": "...", "undo": "..." } }
{ "type": "approval_decided", "round": 1, "decision": "approved | rejected", "reason": "..." }
```

- 반려하면 대안을 한 번만 내고(`round: 2`), 또 반려하면 수동 대응으로 기록합니다.
- 승인 없이는 복구 조치를 실행하지 않습니다.

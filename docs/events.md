# 화면과 에이전트가 주고받는 데이터

화면(`web/`)과 에이전트(`agent/`)가 함께 쓰는 약속입니다. 실제 정의는 [`agent/schemas.py`](../agent/schemas.py)에 있고, 칸마다 자세한 모양은 서버의 `/docs` 화면에서 볼 수 있습니다.
모양을 바꿀 때는 `web/` 과 `agent/` 를 같은 PR에서 함께 고칩니다.

> 지금 서버는 진짜 AI 대신 **가짜 조사**(`agent/fake.py`)를 보냅니다. 수치는 모두 예시입니다.

## 창구 3개

| 창구 | 하는 일 | 보내는 것 |
|---|---|---|
| `POST /investigate` | 조사 시작 | `{}` 또는 `{"alert": {...}}` |
| `GET /status/{run_id}` | 진행 상황 받기 (SSE) | 없음 |
| `POST /approve/{run_id}` | 승인, 반려 | `{"round": 1, "decision": "approved", "reason": ""}` |

- `decision` 은 `approved` 또는 `rejected` 입니다.
- 기다리는 승인 요청이 없거나 `round` 가 다르면 409를 돌려줍니다. 같은 버튼을 두 번 눌러도 한 번만 처리됩니다.
- `{"fake": "uncertain"}` 으로 시작하면 "원인 불확실" 로 끝나는 조사를 볼 수 있습니다.

```ts
const API = "https://agent-api.sunghoyaaa.com"; // 로컬은 http://localhost:8000
const { run_id, status_url } = await fetch(`${API}/investigate`, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: "{}",
}).then((r) => r.json());

const stream = new EventSource(API + status_url);
stream.onmessage = (m) => {
  const event = JSON.parse(m.data);
  if (event.type === "finished") stream.close();
};
```

연결이 끊기면 브라우저가 알아서 다시 붙고, 서버는 못 받은 이벤트부터 이어서 보냅니다. 화면을 새로 열면 처음부터 다시 보냅니다.

## 이벤트

모든 이벤트에 `type`, `seq`(1부터 차례로), `run_id`, `at`(시간대가 붙은 시각), `example` 이 있습니다.

`example` 이 `true` 면 실제 조사 결과가 아니라 `agent/fake.py` 에 미리 써 둔 예시입니다. 화면은 여기에 "예시" 를 붙입니다. 진짜 AI 로 바꾼 단계는 `fake.py` 를 거치지 않으므로 표시가 저절로 사라집니다.

| 단계 | `type` | 담긴 것 |
|---|---|---|
| ① 알림 | `alert_received` | `alert` |
| ② 조사 | `router_decision` | 심각도, 담당, 조사 범위, 비슷한 과거 장애 |
| | `agent_started` | 담당, `round` (0 = 첫 조사, 1~2 = 재조사) |
| | `tool_call` → `tool_result` | 생각, 도구, 결과 기록. `call_id` 가 같은 것끼리 짝 |
| | `extra_check_started` → `extra_check_done` | 추가 확인. `check_id` 가 같은 것끼리 짝 |
| | `agent_done` | `report` (아래 "담당 AI의 보고") |
| ③ 분석 | `retry_requested` | 재조사할 담당과 질문. 최대 2번 |
| | `analysis_done` | `diagnosis` (아래 "지휘관의 결과") |
| | `cause_uncertain` | 원인 후보와 재조사 기록 |
| ④ 승인 | `approval_requested` | `round`, `plan`. 여기서 사람을 기다림 |
| | `approval_decided` | 승인 또는 반려, 사유 |
| ⑤ 복구 확인 | `recovery_checked` | 실행 기록, 지표 전후 비교 |
| ⑥ 보고서 | `report_ready` | `report` |
| 끝 | `finished` | `outcome` |

`outcome` 은 `recovered`(복구됨), `manual`(두 번 반려되어 수동 대응), `uncertain`(원인 불확실), `failed`(조사 중 오류) 중 하나입니다.

세 담당은 동시에 움직이므로 이벤트가 섞여서 옵니다. `agent` 로 나눠서 보여 줍니다.

## 담당 AI의 보고

B, C, D가 만드는 담당 AI는 모두 이 모양으로 보고합니다. (`AgentReport`)

```json
{
  "agent": "dependency",
  "conclusion": "14:05부터 payment 실패율이 51%로 올랐다",
  "suspects": [
    { "cause": "payment 자체 오류", "confidence": "high",
      "evidence_ids": ["metric-payment-err-1405", "log-payment-1405-03"] }
  ],
  "ruled_out": [
    { "cause": "Kafka 밀림", "reason": "쌓인 주문이 평소 범위다",
      "evidence_ids": ["metric-kafka-lag-1407"] }
  ],
  "unknowns": []
}
```

- `agent` 는 `service`, `dependency`, `infra` 중 하나입니다.
- `confidence` 는 `high`, `medium`, `low` 입니다. 고르는 기준은 [`common.md`](../agent/prompts/common.md)에 있습니다.
- `suspects` 와 `ruled_out` 에는 근거가 하나 이상 있어야 합니다. 근거가 없으면 `unknowns` 에 씁니다.

## 조회 기록

C가 만드는 도구는 결과를 이 모양으로 돌려줍니다. (`Record`)

```json
{
  "id": "metric-payment-err-1405",
  "source": "prometheus",
  "at": "2026-12-17T14:05:00+09:00",
  "summary": "payment 실패율 0% → 51%",
  "raw": { "service": "payment", "metric": "error_rate_pct", "value": 51.0 }
}
```

- 근거는 항상 기록의 `id` 로 가리킵니다. 화면은 앞서 받은 `records` 에서 같은 `id` 를 찾아 보여 줍니다.
- 같은 기록은 다시 조회해도 `id` 가 같아야 합니다.

## 지휘관의 결과

`analysis_done` 의 `diagnosis` 입니다.

| 칸 | 내용 |
|---|---|
| `cause` | 원인 한 문장 |
| `target` | 원인이 된 프로그램 이름. 채점기가 정답과 비교 |
| `confidence`, `evidence_ids` | 확신 정도와 근거 |
| `chain` | 원인에서 증상까지 이어지는 순서 |
| `timeline` | 시간순 정리. `role` 은 `cause`, `symptom`, `unrelated`, `action` |
| `ruled_out` | 아니었던 원인과 이유. `found_by` 는 담당 이름 또는 `extra`(추가 확인) |
| `checks` | 결론 검토 항목과 통과 여부 |

## 지금 화면에서 바꿀 이름

| 지금 화면 | 바뀐 값 |
|---|---|
| `App` | `service` (서비스 담당) |
| `DB` | `dependency` (의존성 담당: 결제, Kafka, DB, 캐시) |
| `Infra` | `infra` (인프라 담당) |
| `추가 확인` | `extra` |

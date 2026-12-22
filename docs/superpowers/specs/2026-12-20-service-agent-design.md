# 서비스 담당 AI와 에러 감시 프로그램 (설계, 2026-12-20)

B(wood) 작업. 2026-12-20 wood 승인: "Prometheus 감시 방식으로 그렇게 만들어줘".

## 왜
백엔드 개발자가 OTel Demo에서 낼 수 있는 에러를 **알아채고(감시) → 분석하고(서비스 담당 AI) → 근거로 제안(지휘관)** 하는 흐름을 팀 에이전트 서버에 실제로 붙인다. 팀 구조에서 서비스 담당 AI만 비어 있다.

## 목표
1. **감시 프로그램** `agent/watcher.py`: 30초마다 Prometheus에서 서비스별 스팬 에러율과 p95 응답 시간을 계산(대시보드와 같은 조회식). 기준을 넘으면 팀 약속 모양 그대로 `POST {AGENT_API_URL}/investigate` 에 `{"alert": {source, service, rule, value, fired_at}}` 를 보낸다.
2. **서비스 담당 AI** `agent/agents/service.py` + `prompts/service.md`: 알림 받은 서비스의 에러 트레이스(Jaeger) → 예외가 난 스팬 → 같은 시간 에러 로그(OpenSearch) → 스팬 지표 추세를 보고 `AgentReport(agent="service")` 를 낸다. "에러가 보이는 곳 ≠ 원인이 있는 곳"을 따라간다(예: checkout 에러의 원인이 payment 호출).
3. **LLM 연결** `agent/agents/llm_openai.py`: 의존성 AI가 정해 둔 주입형 `llm(messages, tools)` 모양을 OpenAI 호환 API로 구현. `OPENAI_BASE_URL` 로 Ollama(ser9)도 쓸 수 있다.
4. **그래프 연결**: `graph.agent()` 에서 `service` 자리에 붙인다(인프라와 같은 방식, 키 없으면 가짜 그대로).
5. **에러 목록 문서** `docs/backend_errors.md`: 백엔드 관점 OTel Demo 에러(플래그), 증상, 스팬·로그 단서, 헷갈리는 원인.

## 하지 않는 것
- 팀 데이터 모양(schemas.py, events.md) 변경, 알림 칸 추가
- 복구 제안(지휘관 A 몫), 서버를 바꾸는 행동(조회만)
- Grafana 경보 규칙, 챗봇(별도 진행)

## 정한 값
- 조회식(대시보드 core.js와 동일): `srv = span_kind=~"SPAN_KIND_SERVER|SPAN_KIND_CONSUMER"`, 창 2분
  - 에러율 `sum by (service_name)(rate(traces_span_metrics_calls_total{srv,status_code="STATUS_CODE_ERROR"}[2m])) / sum by (service_name)(rate(traces_span_metrics_calls_total{srv}[2m]))`
  - p95 `histogram_quantile(0.95, sum by (service_name, le)(rate(traces_span_metrics_duration_milliseconds_bucket{srv}[2m])))`
- 기준: 대시보드 빨강과 같게 에러율 ≥ 5%, p95 ≥ 1500ms (환경 변수로 바꿈). 대시보드 노랑(2%, 500ms)은 경보하지 않음(거짓 경보 방지).
- 2번 연속 넘으면 경보, 같은 서비스·규칙은 10분 동안 다시 보내지 않음. 초당 요청 0.02 미만 서비스는 무시(ser9 실측 payment 0.083).
- rule 이름: `span_error_ratio`, `span_p95_latency`. value 예: `"7.3%"`, `"1830ms"`. source `prometheus`.
- 서비스 AI 도구: search_traces, get_trace, get_logs, query_range, query_instant (쿠버네티스 도구는 인프라 담당 몫이라 뺌). 최대 5번(common.md).

## 접근 방식 (고른 것)
- **A. 감시 프로그램 + 서비스 AI (채택)**: 대시보드 빨강과 같은 숫자로 알아채고, 팀 서버의 기존 창구를 그대로 쓴다.
- B. Grafana 경보 규칙 + webhook: 공용 장비 Grafana 설정을 바꿔야 하고 규칙이 비어 있음. 기각.
- C. 수동 버튼만: 알아채기가 빠짐. 발표용 보조로만.

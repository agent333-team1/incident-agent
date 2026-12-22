# 서비스 담당 AI + 에러 감시 프로그램 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Prometheus 스팬 에러율로 장애를 알아채 `/investigate` 를 부르고, 서비스 담당 AI가 트레이스·로그로 원인을 보고하게 한다.

**Architecture:** `watcher.py` 는 독립 실행 프로그램(Prometheus → HTTP POST). `agents/service.py` 는 의존성 AI(`agents/dependency.py`)의 조사 도구 모양(ToolRequest, FinalReport, build_report, Toolbox)을 재사용하는 ReAct 루프. `agents/llm_openai.py` 가 주입형 llm 을 OpenAI 호환 API로 구현. graph.py 에서 service 자리에 연결.

**Tech Stack:** Python 3.12, FastAPI, LangGraph, openai SDK(OpenAI 호환, Ollama 가능), pytest

**Spec:** `docs/superpowers/specs/2026-12-20-service-agent-design.md`

## Global Constraints
- 팀 스키마(`agent/schemas.py`) 와 알림 칸(source, service, rule, value 문자열, fired_at 시간대 포함) 변경 금지
- 조회만 한다. 도구 최대 5번, 같은 조건 재호출 금지(common.md)
- 비밀 값은 환경 변수만. 새 의존성 추가 금지(openai 는 이미 있음)
- 키가 없으면(`OPENAI_API_KEY` 없음 또는 `SERVICE_AGENT=fake`) 기존 가짜 조사 그대로

## Review Focus
- Prometheus 가 꺼져 있거나 오류 → 감시 프로그램이 죽지 않고 로그 남기고 다음 주기 계속 (Task 1 테스트)
- 요청이 거의 없는 서비스의 NaN/작은 분모 에러율 → 경보하지 않음 (Task 1 테스트)
- LLM 이 없는 도구(쿠버네티스 등)나 잘못된 JSON 인자를 부름 → 조사 계속, 막힌 요청으로 처리 (Task 3 테스트)
- LLM 이 지어낸 근거 id → 근거에서 빠지고 unknowns 에 남음 (build_report 재사용, Task 3 테스트)
- 에이전트 서버가 4xx/5xx 응답 → 쿨다운을 걸지 않아 다음 주기에 다시 보냄 (Task 1 테스트)

---

### Task 1: 감시 프로그램 `agent/watcher.py`
**Files:** Create `agent/watcher.py`, Test `agent/tests/test_watcher.py`
**Interfaces:** Produces
- `QUERIES: dict[str, str]` (키 `span_error_ratio`, `span_p95_latency`)
- `class Watcher(fetch, post, *, err_limit=0.05, p95_limit_ms=1500, min_rps=0.1, need=2, cooldown=timedelta(minutes=10))`
- `Watcher.check(now: datetime) -> list[s.Alert]` (조회·판단, 보낸 것만 돌려줌)
- `main()` : 환경 변수 `PROMETHEUS_URL`, `AGENT_API_URL`, `WATCH_INTERVAL`(30), `WATCH_ERR_LIMIT`, `WATCH_P95_MS` 읽고 무한 반복
- [ ] 테스트: 에러율 0.07 두 번 연속 → `Alert(rule="span_error_ratio", value="7.0%")` 1건, 한 번만 → 0건, 쿨다운 안 → 0건, rps 0.05 → 0건, NaN → 0건, fetch 예외 → 0건이고 예외 안 남, post 실패 → 다음 check 에서 다시 보냄, p95 1830 두 번 → `value="1830ms"`
- [ ] 구현 후 `pytest tests/test_watcher.py -q` 통과, 커밋

### Task 2: LLM 연결 `agent/agents/llm_openai.py`
**Files:** Create, Test `agent/tests/test_llm_openai.py`
**Interfaces:** Produces `make_llm(client=None, model=None) -> dependency.LLM`. Toolbox.specs() 를 OpenAI function 으로 바꾸며 각 도구에 `thought`(필수) 추가, 보고용 `submit_report` 함수 추가. 도구 호출 → `ToolRequest(thought, tool, args-thought)`, submit_report → `FinalReport`, 도구 호출 없는 답 → 글을 JSON 으로 읽어 보고, 실패 시 `FinalReport(conclusion=글, unknowns=["보고 형식 아님"])`. messages 의 `tool` 역할은 OpenAI 규칙(tool_call_id)에 맞게 바꿔 보낸다.
- [ ] 테스트(가짜 client): 도구 호출 변환, submit_report 변환, 잘못된 arguments JSON → ToolRequest(args={}) 가 아니라 ToolRequest 로 넘기되 args 는 빈 dict
- [ ] 통과, 커밋

### Task 3: 서비스 담당 AI `agent/agents/service.py` + `agent/prompts/service.md`
**Files:** Create both, Test `agent/tests/test_service_agent.py`
**Interfaces:** Consumes `dependency.ToolRequest, FinalReport, build_report, tool_message, Violation, Investigation`, `Toolbox`. Produces
- `ALLOWED_TOOLS = {"search_traces","get_trace","get_logs","query_range","query_instant"}`
- `async investigate(alert, scope, llm, toolbox, *, round=0, question=None, prior_records=(), emit=None, clock=now) -> dependency.Investigation` (모든 이벤트·보고 `agent="service"`)
- `enabled() -> bool`, `async run(alert, scope, write) -> tuple[s.AgentReport, int]` (graph 용)
- [ ] 테스트: 정해 둔 llm 응답 순서로 search_traces → get_trace → 보고, 이벤트 순서 AgentStarted/ToolCall/ToolResult/AgentDone 이고 agent 가 모두 service; 허용 밖 도구 → 막힘; 지어낸 id → unknowns 에 FABRICATED_MARK
- [ ] 통과, 커밋

### Task 4: 그래프 연결 + 에러 목록 문서
**Files:** Modify `agent/graph.py`, `.env.example`; Create `docs/backend_errors.md`
- [ ] `agent()` 에 `if inp["name"] == "service" and service.enabled(): ...` (infra 와 같은 모양)
- [ ] `.env.example` 에 `AGENT_API_URL, WATCH_*, SERVICE_AGENT, OPENAI_BASE_URL` 설명
- [ ] 전체 `pytest -q` 통과, 커밋

### Task 5: 실제 검증 (ser9)
- [ ] ser9 접속되면 `paymentFailure` 켜고 감시 프로그램 → 로컬 에이전트 서버 → 서비스 AI 보고 확인(공용 장비라 wood 확인 후)

"""조회 Tool 호출 어댑터. LLM 이 이름과 인자(JSON)로 부르면 기존 조회 Tool 함수를 실행하고 ToolOutput 을 돌려준다.

- 이름은 기존 함수 이름 그대로다 (get_logs, query_instant, query_range, search_traces, get_trace, get_events, get_pod_status).
  화면에 보일 이름(fake.py 의 get_traces 등)과 맞추는 일은 팀과 정해야 해서 여기서는 바꾸지 않았다.
- 인자를 검사한다. 모르는 도구, 모르는 인자, 틀린 타입, 시간대 없는 시각은 ToolArgError 다.
- 시간을 생략하면 조사 범위(Scope)를 쓴다. "지금"은 쓰지 않는다 (녹화 데이터로 다시 돌려도 같은 요청이 되게 하려고).
- 실시간과 녹화 재생: fetchers 로 Tool 별 가져오기 함수를 바꿔 끼울 수 있다 (키: opensearch, prometheus, jaeger, kubernetes).
  주지 않으면 환경 변수의 실제 서버로 간다. 녹화 파일 형식은 정하지 않았다.
- namespace 는 조사 범위에 없어서 defaults["namespace"] 로 받는다. 값은 팀이 정해야 해서 코드에 넣지 않았다.
"""

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import schemas as s
from tools import common, jaeger, kubernetes, opensearch, prometheus, runbook

PARAM_TYPES = {"string": str, "integer": int, "boolean": bool, "array": list}
MIN_STEP_SECONDS = 15
TARGET_POINTS = 120  # step 을 생략하면 구간에 이 정도 점이 나오게 한다


class ToolArgError(ValueError):
    """도구 이름이나 인자가 잘못됐다. 도구를 실행하지 않았다."""


@dataclass(frozen=True)
class Param:
    type: str
    description: str
    required: bool = False


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    params: dict[str, Param]
    run: Callable[["Toolbox", dict[str, Any], s.Scope], common.ToolOutput]


def when(args: dict[str, Any], key: str, default: datetime) -> datetime:
    value = args.get(key)
    if value is None:
        return default
    try:
        return common.parse_time(value)
    except (TypeError, ValueError):
        raise ToolArgError(f"{key} 는 시간대가 있는 시각이어야 합니다 (예: 2026-12-18T22:15:00Z)") from None


def default_step(start: datetime, end: datetime) -> int:
    span = (common.to_utc(end) - common.to_utc(start)).total_seconds()
    return max(MIN_STEP_SECONDS, math.ceil(span / TARGET_POINTS))


class Toolbox:
    def __init__(self, *, defaults: Mapping[str, str] | None = None, fetchers: Mapping[str, Callable] | None = None,
                 extra: Sequence[str] = ()):
        """extra: 기본으로는 빠져 있는 도구 중 더 줄 것 (지금은 search_runbook 하나. 서비스 담당만 받는다)."""
        self.defaults = dict(defaults or {})
        self.fetchers = dict(fetchers or {})
        self.tools = {tool.name: tool for tool in TOOLS}
        self.tools |= {tool.name: tool for tool in EXTRA_TOOLS if tool.name in extra}

    def fetcher(self, name: str) -> Callable | None:
        return self.fetchers.get(name)

    def specs(self) -> list[dict[str, Any]]:
        """LLM 에게 알려 줄 도구 설명. 제공자에 맞는 모양으로 바꾸는 일은 LLM 연결 쪽이 한다."""
        return [{
            "name": t.name, "description": t.description,
            "parameters": {"type": "object",
                           "properties": {k: {"type": p.type, "description": p.description} for k, p in t.params.items()},
                           "required": [k for k, p in t.params.items() if p.required]},
        } for t in self.tools.values()]

    def check(self, name: str, args: Any) -> Tool:
        tool = self.tools.get(name) if isinstance(name, str) else None
        if tool is None:
            raise ToolArgError(f"모르는 도구입니다: {name!r} (쓸 수 있는 도구: {', '.join(self.tools)})")
        if not isinstance(args, dict):
            raise ToolArgError("인자는 JSON 객체여야 합니다")
        unknown = [k for k in args if k not in tool.params]
        if unknown:
            raise ToolArgError(f"{name} 에 없는 인자입니다: {', '.join(map(str, unknown))}")
        for key, param in tool.params.items():
            value = args.get(key)
            if value is None:
                if param.required:
                    raise ToolArgError(f"{name} 에 {key} 가 필요합니다")
                continue
            if param.type == "array" and isinstance(value, str):  # 하나만 줄 때는 글자 하나도 받는다
                continue
            ok = isinstance(value, PARAM_TYPES[param.type]) and not (param.type == "integer" and isinstance(value, bool))
            if param.type == "array" and isinstance(value, list):
                ok = all(isinstance(v, str) for v in value)
            if not ok:
                raise ToolArgError(f"{name} 의 {key} 는 {param.type} 여야 합니다")
        return tool

    def execute(self, name: str, args: Any, scope: s.Scope) -> common.ToolOutput:
        """도구를 실행한다. 잘못된 호출은 ToolArgError, 서버 문제는 status="error" 인 결과다."""
        tool = self.check(name, args)
        try:
            return tool.run(self, args, scope)
        except ToolArgError:
            raise
        except ValueError as error:  # Tool 함수가 입력을 거부한 경우 (시간 순서, 이름 규칙 등)
            raise ToolArgError(str(error)) from None


# ---- 도구별 실행 ----


def run_get_logs(box: Toolbox, a: dict[str, Any], scope: s.Scope) -> common.ToolOutput:
    return opensearch.get_logs(
        a["service"], when(a, "start", scope.start), when(a, "end", scope.end), a.get("severity"), a.get("keyword"),
        a.get("limit") or opensearch.DEFAULT_LIMIT, search=box.fetcher("opensearch"))


def run_query_instant(box: Toolbox, a: dict[str, Any], scope: s.Scope) -> common.ToolOutput:
    return prometheus.query_instant(a["query"], when(a, "at", scope.end), fetch=box.fetcher("prometheus"))


def run_query_range(box: Toolbox, a: dict[str, Any], scope: s.Scope) -> common.ToolOutput:
    start, end = when(a, "start", scope.start), when(a, "end", scope.end)
    return prometheus.query_range(a["query"], start, end, a.get("step_seconds") or default_step(start, end),
                                  fetch=box.fetcher("prometheus"))


def run_search_traces(box: Toolbox, a: dict[str, Any], scope: s.Scope) -> common.ToolOutput:
    return jaeger.search_traces(
        a["service"], when(a, "start", scope.start), when(a, "end", scope.end), a.get("limit") or jaeger.DEFAULT_LIMIT,
        bool(a.get("errors_only")), fetch=box.fetcher("jaeger"))


def run_get_trace(box: Toolbox, a: dict[str, Any], scope: s.Scope) -> common.ToolOutput:
    return jaeger.get_trace(a["trace_id"], fetch=box.fetcher("jaeger"))


def namespace(box: Toolbox, a: dict[str, Any]) -> str:
    value = a.get("namespace") or box.defaults.get("namespace")
    if not value:
        raise ToolArgError("namespace 가 필요합니다 (인자로 주거나 Toolbox 의 defaults 에 정해야 합니다)")
    return value


def run_get_events(box: Toolbox, a: dict[str, Any], scope: s.Scope) -> common.ToolOutput:
    return kubernetes.get_events(namespace(box, a), when(a, "start", scope.start), when(a, "end", scope.end),
                                 a.get("pod"), fetch=box.fetcher("kubernetes"))


def run_get_pod_status(box: Toolbox, a: dict[str, Any], scope: s.Scope) -> common.ToolOutput:
    return kubernetes.get_pod_status(namespace(box, a), a.get("pod"), fetch=box.fetcher("kubernetes"))


def run_search_runbook(box: Toolbox, a: dict[str, Any], scope: s.Scope) -> common.ToolOutput:
    return runbook.search_runbook(a.get("service"), a.get("keyword"), a.get("limit") or runbook.DEFAULT_LIMIT,
                                  fetch=box.fetcher("runbook"))


TIME = "UTC 시각(예: 2026-12-18T22:15:00Z). 생략하면 조사 범위"
TOOLS = [
    Tool("get_logs", "서비스 하나의 로그를 조회한다 (OpenSearch). 최근 것부터 최대 100건", {
        "service": Param("string", "서비스 이름", True), "start": Param("string", f"시작 {TIME}"),
        "end": Param("string", f"끝 {TIME}"), "severity": Param("array", "등급 이름들 (예: error, warn). 생략하면 전체"),
        "keyword": Param("string", "본문에서 찾을 문장"), "limit": Param("integer", "가져올 최대 건수 (1~100)"),
    }, run_get_logs),
    Tool("query_instant", "PromQL 한 줄을 한 시점에서 계산한다 (Prometheus)", {
        "query": Param("string", "PromQL", True), "at": Param("string", f"시점 {TIME.replace('조사 범위', '조사 범위의 끝')}"),
    }, run_query_instant),
    Tool("query_range", "PromQL 한 줄을 시간 구간에서 계산해 변화를 본다 (Prometheus)", {
        "query": Param("string", "PromQL", True), "start": Param("string", f"시작 {TIME}"), "end": Param("string", f"끝 {TIME}"),
        "step_seconds": Param("integer", "점 간격(초). 생략하면 구간에 맞춰 정한다. 점은 최대 500개"),
    }, run_query_range),
    Tool("search_traces", "서비스가 지나간 요청 트레이스를 찾는다 (Jaeger). 오래된 것부터", {
        "service": Param("string", "서비스 이름", True), "start": Param("string", f"시작 {TIME}"), "end": Param("string", f"끝 {TIME}"),
        "limit": Param("integer", "최대 트레이스 수 (1~50)"), "errors_only": Param("boolean", "true 면 오류가 난 트레이스만"),
    }, run_search_traces),
    Tool("get_trace", "Trace ID 로 트레이스 하나를 자세히 본다 (Jaeger)", {
        "trace_id": Param("string", "Trace ID (16진수)", True),
    }, run_get_trace),
    Tool("get_events", "네임스페이스의 쿠버네티스 이벤트를 조회한다. 보통 1시간쯤 뒤 사라진다", {
        "namespace": Param("string", "네임스페이스. 생략하면 기본값"), "pod": Param("string", "파드 이름. 생략하면 전체"),
        "start": Param("string", f"시작 {TIME}"), "end": Param("string", f"끝 {TIME}"),
    }, run_get_events),
    Tool("get_pod_status", "파드의 현재 상태(재시작 횟수, 마지막 종료 이유)를 본다 (쿠버네티스)", {
        "namespace": Param("string", "네임스페이스. 생략하면 기본값"), "pod": Param("string", "파드 이름. 생략하면 전체"),
    }, run_get_pod_status),
]
EXTRA_TOOLS = [
    Tool("search_runbook", "비슷한 과거 장애 사례 카드(증상, 원인, 확인 방법, 조치)를 찾는다 (RunBook). "
         "힌트일 뿐 근거가 아니다. 카드가 말하는 확인 방법을 실제 로그·트레이스·지표로 확인해야 한다", {
        "service": Param("string", "경보가 온 서비스나 의심 서비스 이름. 생략하면 전체"),
        "keyword": Param("string", "증상이나 오류 문구 (예: Invalid token)"), "limit": Param("integer", "최대 카드 수 (1~5, 기본 5)"),
    }, run_search_runbook),
]

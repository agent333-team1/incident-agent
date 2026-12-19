"""Jaeger 트레이스 조회 도구. 읽기 전용(GET /api/traces, GET /api/traces/<id> 두 가지만 부른다).

- search_traces: 서비스와 시간 범위로 트레이스를 찾는다. 트레이스마다 Record 하나(요약)를 돌려준다.
- get_trace:     Trace ID 로 트레이스 하나를 자세히 본다. 트레이스 Record 하나 + 오류가 난 span 마다 Record 하나.

[실시간과 녹화 재생을 같은 함수로]
  두 함수는 `fetch(경로, 파라미터) -> 응답 JSON` 함수를 받는다 (prometheus.py 와 같은 방식).
  주지 않으면 환경 변수의 실제 서버로 보내고, 녹화 재생은 같은 모양의 함수를 넘기면 된다.
  녹화 파일 모양은 팀과 정해야 해서 여기서는 정하지 않았다. 같은 입력이면 (경로, 파라미터)도 항상 같다.
  Trace ID 가 없는 트레이스는 Jaeger 가 "trace not found"(404)로 답하며, 이는 오류가 아니라 "결과 없음"으로 본다.

[환경 변수] 값은 .env 에만 두고 커밋하지 않는다.
  JAEGER_URL       필수. Jaeger 쿼리 서비스 주소 (예: http://localhost:16686). 뒤에 /api/traces 가 붙는다
  JAEGER_TIMEOUT   선택. 기다리는 시간(초). 기본 10
  JAEGER_TOKEN     선택. 있으면 "Authorization: Bearer ..." 로 보낸다
  JAEGER_USER, JAEGER_PASSWORD   선택. 있으면 Basic 인증으로 보낸다
  ⚠ 실제 서버의 접속 주소와 인증은 서버가 꺼져 있어 확인하지 못했다. 위는 가정이다.

[확인된 것 / 가정] 실서버에서는 아직 아무것도 확인하지 못했다.
  Jaeger UI 가 쓰는 JSON API 형식(data 목록, traceID, spans, processes, startTime/duration 은 마이크로초)을 따른다.
  이 API 는 Jaeger 문서에서 내부용으로 분류되어 있어 버전에 따라 달라질 수 있다.
  오류 span 은 tag error=true 또는 otel.status_code=ERROR 로 알아본다 (가정).
  서비스 이름은 코드에 정해 두지 않고 호출하는 쪽이 넘긴다.
"""

import base64
import http.client
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import schemas as s
from tools import common

MAX_RESPONSE_BYTES = 10_000_000
DEFAULT_LIMIT = 20
MAX_TRACES = 50  # 한 번에 가져올 최대 트레이스 수
MAX_SPANS = 100  # get_trace 의 trace Record 에 담는 span 수
MAX_ERROR_SPANS = 20  # get_trace 에서 따로 Record 로 만드는 오류 span 수
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
ERROR_MESSAGE_TAGS = ("otel.status_description", "error.message", "exception.message", "message")  # 가정
TRACE_ID = re.compile(r"^[0-9a-fA-F]{1,32}$")

Fetch = Callable[[str, dict[str, str]], dict[str, Any]]  # (API 경로, 파라미터) -> 응답 JSON


class QueryError(Exception):
    """조회하지 못했을 때. kind 로 원인을 구분한다 (common.ErrorKind)."""

    def __init__(self, kind: common.ErrorKind, message: str):
        super().__init__(message)
        self.kind: common.ErrorKind = kind
        self.message = message


class TraceNotFound(Exception):
    """Jaeger 가 "trace not found"(404)로 답했다. 오류가 아니라 결과 없음이다."""


# ---- 접속 설정과 실제 서버 요청 ----


@dataclass(frozen=True)
class Config:
    url: str
    timeout: float = 10.0
    user: str | None = None
    password: str | None = field(default=None, repr=False)  # 로그나 오류 화면에 찍히지 않게 한다
    token: str | None = field(default=None, repr=False)

    @classmethod
    def from_env(cls) -> "Config":
        url = os.getenv("JAEGER_URL", "").strip()
        if not url:
            raise QueryError("config", "JAEGER_URL 환경 변수가 없습니다")
        if not url.startswith(("http://", "https://")):
            raise QueryError("config", "JAEGER_URL 은 http:// 또는 https:// 로 시작해야 합니다")
        try:
            timeout = float(os.getenv("JAEGER_TIMEOUT", "10"))
        except ValueError:
            raise QueryError("config", "JAEGER_TIMEOUT 은 숫자여야 합니다") from None
        return cls(url=url, timeout=timeout, user=os.getenv("JAEGER_USER") or None,
                   password=os.getenv("JAEGER_PASSWORD") or None, token=os.getenv("JAEGER_TOKEN") or None)

    def headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        elif self.user and self.password is not None:
            headers["Authorization"] = "Basic " + base64.b64encode(f"{self.user}:{self.password}".encode()).decode()
        return headers


def error_body(raw: bytes) -> tuple[str, bool]:
    """오류 응답 본문에서 (읽을 글, Jaeger 형식의 "not found" 인지)를 뽑는다."""
    text = raw.decode("utf-8", "replace")
    not_found = False
    try:
        body = json.loads(text)
        if isinstance(body, dict):
            errors = body.get("errors")
            if isinstance(errors, list) and errors and isinstance(errors[0], dict):
                text = str(errors[0].get("msg") or text)
                not_found = "not found" in text.lower()
            else:
                text = str(body.get("message") or body.get("error") or text)
    except ValueError:
        pass
    return common.clean_text(text, 200), not_found


def http_fetch(config: Config, path: str, params: dict[str, str]) -> dict[str, Any]:
    """Jaeger 에 GET <주소><경로>?<파라미터> 를 보내고 응답 JSON 을 돌려준다."""
    query = f"?{urllib.parse.urlencode(params)}" if params else ""
    request = urllib.request.Request(f"{config.url.rstrip('/')}{path}{query}", headers=config.headers(), method="GET")
    try:
        with urllib.request.urlopen(request, timeout=config.timeout) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as error:  # URLError 의 하위 종류라서 먼저 잡는다
        with error:
            detail, not_found = error_body(error.read(500))
        if error.code == 404 and not_found and path.startswith("/api/traces/"):
            raise TraceNotFound from None  # 길이나 경로가 틀린 404 와 구분하려고 Jaeger 의 메시지까지 본다
        raise QueryError("http", f"Jaeger 가 오류로 답했습니다 (HTTP {error.code}) {detail}") from None
    except (urllib.error.URLError, http.client.HTTPException, OSError) as error:
        reason = getattr(error, "reason", error)
        raise QueryError("connection", f"Jaeger 에 연결하지 못했습니다 ({type(reason).__name__})") from None
    if len(raw) > MAX_RESPONSE_BYTES:
        raise QueryError("response", "응답이 너무 큽니다")
    try:
        data = json.loads(raw)
    except ValueError:
        raise QueryError("response", "응답이 JSON 이 아닙니다 (로그인 화면이 대신 왔을 수 있습니다)") from None
    if not isinstance(data, dict):
        raise QueryError("response", "응답이 JSON 객체가 아닙니다")
    return data


def resolve_fetch(fetch: Fetch | None) -> Fetch:
    """fetch 가 없으면 환경 변수의 실제 서버로 보내는 함수를 만든다. 설정이 없으면 QueryError("config")."""
    if fetch is not None:
        return fetch
    config = Config.from_env()
    return lambda path, params: http_fetch(config, path, params)


# ---- 요청 만들기 (같은 입력이면 항상 같은 (경로, 파라미터)) ----


def to_micros(value: datetime) -> int:
    return (common.to_utc(value) - EPOCH) // timedelta(microseconds=1)


def search_request(
    service: str, start: datetime, end: datetime, limit: int = DEFAULT_LIMIT, errors_only: bool = False
) -> tuple[str, dict[str, str]]:
    if not isinstance(service, str) or not service.strip():
        raise ValueError("service 가 비어 있습니다")
    if to_micros(start) >= to_micros(end):
        raise ValueError("시작 시각이 끝 시각보다 앞이어야 합니다")
    params = {
        "service": service.strip(),
        "start": str(to_micros(start)),
        "end": str(to_micros(end)),
        "limit": str(max(1, min(int(limit), MAX_TRACES))),
    }
    if errors_only:  # 가정: 오류 트레이스는 error=true 태그로 걸러진다
        params["tags"] = json.dumps({"error": "true"}, separators=(",", ":"))
    return "/api/traces", params


def trace_request(trace_id: str) -> tuple[str, dict[str, str]]:
    if not isinstance(trace_id, str) or not TRACE_ID.match(trace_id.strip()):
        raise ValueError("Trace ID 는 16진수 글자(최대 32자)여야 합니다")
    return f"/api/traces/{trace_id.strip().lower()}", {}


# ---- 응답 읽기 ----


def bad(message: str) -> QueryError:
    return QueryError("response", message)


def parse_data(response: dict[str, Any]) -> list[Any]:
    errors = response.get("errors")
    if errors:
        msg = errors[0].get("msg") if isinstance(errors, list) and isinstance(errors[0], dict) else errors
        raise bad(f"Jaeger 응답에 오류가 있습니다 ({common.clean_text(str(msg), 150)})")
    data = response.get("data")
    if not isinstance(data, list):
        raise bad("응답에 data 목록이 없습니다")
    return data


def tag_map(tags: Any) -> dict[str, Any]:
    if not isinstance(tags, list):
        return {}
    return {t["key"]: t.get("value") for t in tags if isinstance(t, dict) and isinstance(t.get("key"), str)}


def is_error(tags: dict[str, Any]) -> bool:
    return str(tags.get("error")).lower() == "true" or str(tags.get("otel.status_code")).upper() == "ERROR"


@dataclass(frozen=True)
class Span:
    span_id: str
    parent_id: str | None
    service: str
    operation: str
    start: datetime
    duration_ms: float
    error: bool
    message: str | None
    tags: dict[str, Any]


@dataclass(frozen=True)
class Trace:
    trace_id: str
    spans: list[Span]  # 시작 시각 순
    root: Span
    start: datetime
    duration_ms: float


def parse_trace(raw: Any) -> Trace:
    if not isinstance(raw, dict) or not isinstance(raw.get("traceID"), str) or not isinstance(raw.get("spans"), list) or not raw["spans"]:
        raise bad("트레이스 모양이 예상과 다릅니다 (traceID, spans)")
    processes = raw.get("processes") if isinstance(raw.get("processes"), dict) else {}
    spans = []
    for item in raw["spans"]:
        try:
            tags = tag_map(item.get("tags"))
            parents = [r["spanID"] for r in item.get("references") or [] if r.get("refType") == "CHILD_OF"]
            process = processes.get(item["processID"]) or {}
            message = next((str(tags[k]) for k in ERROR_MESSAGE_TAGS if tags.get(k)), None)
            spans.append(Span(
                span_id=str(item["spanID"]), parent_id=parents[0] if parents else None,
                service=str(process.get("serviceName") or "unknown"), operation=str(item["operationName"]),
                start=EPOCH + timedelta(microseconds=int(item["startTime"])), duration_ms=int(item["duration"]) / 1000,
                error=is_error(tags), message=common.clean_text(message, 200) if message else None, tags=tags,
            ))
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            raise bad("span 모양이 예상과 다릅니다 (spanID, operationName, startTime, duration, processID)") from None
    spans.sort(key=lambda sp: sp.start)
    ids = {sp.span_id for sp in spans}
    root = next((sp for sp in spans if sp.parent_id is None or sp.parent_id not in ids), spans[0])
    start = spans[0].start
    end = max(sp.start + timedelta(milliseconds=sp.duration_ms) for sp in spans)
    return Trace(raw["traceID"], spans, root, start, (end - start).total_seconds() * 1000)


def ms(value: float) -> str:
    return f"{value:.4g}"


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:30] or "unknown"


def trace_record(trace: Trace, with_spans: bool = False) -> s.Record:
    """트레이스 하나를 Record 로. id 는 같은 트레이스면 검색으로 보나 상세로 보나 같다."""
    errors = [sp for sp in trace.spans if sp.error]
    services = Counter(sp.service for sp in trace.spans)
    failing = Counter(sp.service for sp in errors)
    summary = f"{trace.root.service} {trace.root.operation}: span {len(trace.spans)}개, {ms(trace.duration_ms)}ms"
    summary += (", 오류 span " + ", ".join(f"{name} {n}" for name, n in failing.items())) if errors else ", 오류 span 없음"
    raw: dict[str, Any] = {
        "trace_id": trace.trace_id, "root_service": trace.root.service, "root_operation": trace.root.operation,
        "start": common.format_time(trace.start), "duration_ms": trace.duration_ms, "span_count": len(trace.spans),
        "services": dict(services), "error_span_count": len(errors), "error_services": dict(failing),
    }
    if with_spans:
        raw["spans"] = [{
            "span_id": sp.span_id, "parent_span_id": sp.parent_id, "service": sp.service, "operation": sp.operation,
            "start_offset_ms": (sp.start - trace.start).total_seconds() * 1000, "duration_ms": sp.duration_ms,
            "error": sp.error, "error_message": sp.message,
        } for sp in trace.spans[:MAX_SPANS]]
        raw["spans_truncated"] = max(0, len(trace.spans) - MAX_SPANS)
    return s.Record(
        id=common.make_record_id("trace", slug(trace.root.service), trace.trace_id),
        source="jaeger", at=trace.start, summary=common.clean_text(summary, 300), raw=raw,
    )


def span_record(trace: Trace, span: Span) -> s.Record:
    detail = f" ({common.clean_text(span.message, 120)})" if span.message else ""
    return s.Record(
        id=common.make_record_id("span", slug(span.service), f"{trace.trace_id}-{span.span_id}"),
        source="jaeger", at=span.start,
        summary=common.clean_text(f"{span.service} {span.operation} 오류, {ms(span.duration_ms)}ms{detail}", 300),
        raw={
            "trace_id": trace.trace_id, "span_id": span.span_id, "parent_span_id": span.parent_id,
            "service": span.service, "operation": span.operation, "duration_ms": span.duration_ms,
            "error_message": span.message,
            "tags": {k: common.clean_text(str(v), 200) for k, v in list(span.tags.items())[:20]},
        },
    )


# ---- 도구 본체 ----


def failed(error: QueryError) -> common.ToolOutput:
    return common.ToolOutput(
        status="error", error_kind=error.kind,
        summary=f"트레이스를 조회하지 못했다 ({error.message}). 트레이스가 있는지 없는지 알 수 없다",
    )


def empty(what: str) -> common.ToolOutput:
    return common.ToolOutput(
        status="empty",
        summary=f"{what}. 조회는 됐지만 해당하는 트레이스가 없다. 정상이라는 뜻이 아니라 확인하지 못했다는 뜻이다 "
                "(서비스 이름, 시간 범위, Trace ID 를 확인할 것. 오래된 트레이스는 보관 기간이 지나 없을 수 있다)",
    )


def search_traces(
    service: str, start: datetime, end: datetime, limit: int = DEFAULT_LIMIT, errors_only: bool = False,
    *, fetch: Fetch | None = None,
) -> common.ToolOutput:
    """서비스 하나가 지나간 트레이스를 시간 범위 안에서 찾는다. 오래된 순으로 돌려준다.

    limit 은 1~50 (기본 20). errors_only=True 면 오류가 난 트레이스만 찾는다 (가정: error=true 태그).
    Record 는 트레이스마다 하나다. raw 에 trace_id, root_service, services(서비스별 span 수), error_services 가 있다.
    잘못된 입력(빈 service, 시간대 없음, 시작이 끝보다 늦음)은 ValueError, 서버 문제는 status="error" 다.
    """
    path, params = search_request(service, start, end, limit, errors_only)
    what = f"{params['service']} 트레이스 0건 (UTC {common.format_time(start)} ~ {common.format_time(end)}{', 오류만' if errors_only else ''})"
    try:
        traces = [parse_trace(item) for item in parse_data(resolve_fetch(fetch)(path, params))]
    except QueryError as error:
        return failed(error)
    except TraceNotFound:  # 검색 경로에서는 쓰이지 않는다. 들어오면 경로가 틀린 것이다
        return failed(QueryError("response", "검색에서 not found 가 왔습니다"))
    if not traces:
        return empty(what)
    traces.sort(key=lambda t: t.start)
    records = [trace_record(t) for t in traces]
    failing = [t for t in traces if any(sp.error for sp in t.spans)]
    summary = f"{params['service']} 트레이스 {len(traces)}건 (오류 있는 트레이스 {len(failing)}건)"
    if len(traces) == int(params["limit"]):
        summary += f". 최대 {params['limit']}건까지만 가져왔을 수 있다"
    return common.ToolOutput(status="ok", summary=summary, records=records)


def get_trace(trace_id: str, *, fetch: Fetch | None = None) -> common.ToolOutput:
    """Trace ID 로 트레이스 하나를 자세히 본다.

    Record: 트레이스 1건(raw["spans"] 에 span 목록, 최대 100개) + 오류가 난 span 마다 1건(최대 20개).
    없는 Trace ID 는 status="empty" 다. Trace ID 가 16진수가 아니면 ValueError 다.
    """
    path, params = trace_request(trace_id)
    what = f"Trace ID {trace_id.strip().lower()}"
    try:
        data = parse_data(resolve_fetch(fetch)(path, params))
        if not data:
            return empty(what)
        trace = parse_trace(data[0])
    except QueryError as error:
        return failed(error)
    except TraceNotFound:
        return empty(what)
    errors = [sp for sp in trace.spans if sp.error]
    records = [trace_record(trace, with_spans=True), *(span_record(trace, sp) for sp in errors[:MAX_ERROR_SPANS])]
    summary = records[0].summary
    if errors:
        summary += ". 오류 span: " + "; ".join(r.summary for r in records[1:4]) + (f" 외 {len(errors) - 3}개" if len(errors) > 3 else "")
    return common.ToolOutput(status="ok", summary=summary, records=records)

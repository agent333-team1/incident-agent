"""OpenSearch 로그 조회 도구 get_logs. 읽기 전용(_search 요청 하나만 보낸다).

[환경 변수] 값은 .env 에만 두고 커밋하지 않는다.
  OPENSEARCH_URL        필수. 예) http://localhost:9200 (주소 뒤에 /otel-logs-*/_search 가 붙는다)
  OPENSEARCH_INDEX      선택. 기본 otel-logs-*
  OPENSEARCH_TIMEOUT    선택. 기다리는 시간(초). 기본 10
  OPENSEARCH_TOKEN      선택. 있으면 "Authorization: Bearer ..." 로 보낸다
  OPENSEARCH_USER, OPENSEARCH_PASSWORD   선택. 있으면 Basic 인증으로 보낸다
  ⚠ 파이썬에서 쓸 실제 인증 방식은 아직 확정되지 않았다. 위 두 방식은 가정이며, 인증이 없으면 헤더를 보내지 않는다.
  ⚠ 브라우저(Headlamp)의 Cookie 인증은 쓰지 않는다.

[검색 필드] 확인됨 / 가정을 구분한다.
  확인됨: resource.service.name.keyword (Headlamp 에서 본 실제 요청), @timestamp, body, severity.text/number (실제 응답 구조)
  실서버에서 확인됨: @timestamp 범위 검색, body 문장 검색(대소문자 무시), 응답 껍데기, severity.number 범위 검색
  백데이터(#19, 실서버 녹화)에서 확인됨: attributes 안의 "exception.message", "exception.type" (점이 든 키 하나).
    본문(body)은 "failed to query product" 처럼 짧고, 실제 이유("dial tcp ...:5432: connect: connection refused")는
    exception.message 에만 있는 경우가 많다. 그래서 함께 가져온다 (exception.stacktrace 는 길어서 가져오지 않는다)
  가정:   - 등급 범위는 OpenTelemetry 표준을 따른다. 이 서버에서 본 값은 info=9, error=17 뿐이다 (warn, fatal 등은 로그가 없어 미확인)
          - 서비스마다 severity.text 표기가 다르다 (info, INFO, Information). 그래서 등급은 severity.number 로 찾는다
          - @timestamp 의 min/max 집계(첫/마지막 로그 시각)가 된다. 날짜 필드라 될 것으로 보지만 실서버에서는 아직 확인하지 않았다.
            집계가 오지 않으면 그 문장만 빠지고 조회는 그대로 된다
  trace_id 같은 다른 필드는 아직 모르므로 가져오지 않는다.
"""

import base64
import http.client
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import schemas as s
from tools import common

DEFAULT_INDEX = "otel-logs-*"
DEFAULT_LIMIT = 50
MAX_LIMIT = 100  # AI 에게 한 번에 너무 많은 로그가 가지 않게 막는다
MAX_RESPONSE_BYTES = 5_000_000
SUMMARY_LEN = 200  # Record.summary 에 담는 본문 길이
RAW_BODY_LEN = 1000  # Record.raw 에 담는 본문 길이

SERVICE_FIELD = "resource.service.name.keyword"  # 확인됨
TIME_FIELD = "@timestamp"  # 확인됨
SEVERITY_FIELD = "severity.text"  # 응답 구조 확인됨, 검색 타입은 가정
BODY_FIELD = "body"  # 응답 구조 확인됨, 검색 타입은 가정
EXCEPTION_MESSAGE_FIELD = "attributes.exception.message"  # 백데이터에서 확인됨
EXCEPTION_TYPE_FIELD = "attributes.exception.type"  # 백데이터에서 확인됨
SOURCE_FIELDS = [TIME_FIELD, "body", "severity", EXCEPTION_MESSAGE_FIELD, EXCEPTION_TYPE_FIELD]
EXCEPTION_SUMMARY_LEN = 200  # Record.summary 에 덧붙이는 예외 문장 길이
FIRST_AGG, LAST_AGG = "first_at", "last_at"  # 조건에 맞는 로그 전체의 첫/마지막 시각 (가져온 건수와 무관)

Search = Callable[[dict[str, Any]], dict[str, Any]]  # 검색 JSON 을 받아 응답 JSON 을 돌려주는 함수


class SearchError(Exception):
    """조회하지 못했을 때. kind 로 원인을 구분한다 (common.ErrorKind)."""

    def __init__(self, kind: common.ErrorKind, message: str):
        super().__init__(message)
        self.kind: common.ErrorKind = kind
        self.message = message


# ---- 접속 설정 ----


@dataclass(frozen=True)
class Config:
    url: str
    index: str = DEFAULT_INDEX
    timeout: float = 10.0
    user: str | None = None
    password: str | None = field(default=None, repr=False)  # 로그나 오류 화면에 찍히지 않게 한다
    token: str | None = field(default=None, repr=False)

    @classmethod
    def from_env(cls) -> "Config":
        url = os.getenv("OPENSEARCH_URL", "").strip()
        if not url:
            raise SearchError("config", "OPENSEARCH_URL 환경 변수가 없습니다")
        if not url.startswith(("http://", "https://")):
            raise SearchError("config", "OPENSEARCH_URL 은 http:// 또는 https:// 로 시작해야 합니다")
        try:
            timeout = float(os.getenv("OPENSEARCH_TIMEOUT", "10"))
        except ValueError:
            raise SearchError("config", "OPENSEARCH_TIMEOUT 은 숫자여야 합니다") from None
        return cls(
            url=url,
            index=os.getenv("OPENSEARCH_INDEX", "").strip() or DEFAULT_INDEX,
            timeout=timeout,
            user=os.getenv("OPENSEARCH_USER") or None,
            password=os.getenv("OPENSEARCH_PASSWORD") or None,
            token=os.getenv("OPENSEARCH_TOKEN") or None,
        )

    def headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        elif self.user and self.password is not None:
            headers["Authorization"] = "Basic " + base64.b64encode(f"{self.user}:{self.password}".encode()).decode()
        return headers


# ---- 실제 서버에 요청 보내기 ----


def http_search(config: Config, body: dict[str, Any]) -> dict[str, Any]:
    """OpenSearch 에 POST <주소>/<인덱스>/_search 를 보내고 응답 JSON 을 돌려준다."""
    index = urllib.parse.quote(config.index, safe="*,-_.")
    request = urllib.request.Request(
        f"{config.url.rstrip('/')}/{index}/_search",
        data=json.dumps(body).encode(),
        headers=config.headers(),
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=config.timeout) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as error:  # URLError 의 하위 종류라서 먼저 잡는다
        with error:  # 오류 응답도 읽고 나면 닫는다
            detail = common.clean_text(error.read(300).decode("utf-8", "replace"), 150)
        raise SearchError("http", f"OpenSearch 가 오류로 답했습니다 (HTTP {error.code}) {detail}") from None
    except (urllib.error.URLError, http.client.HTTPException, OSError) as error:
        reason = getattr(error, "reason", error)
        raise SearchError("connection", f"OpenSearch 에 연결하지 못했습니다 ({type(reason).__name__})") from None
    if len(raw) > MAX_RESPONSE_BYTES:
        raise SearchError("response", "응답이 너무 큽니다")
    try:
        data = json.loads(raw)
    except ValueError:
        raise SearchError("response", "응답이 JSON 이 아닙니다 (로그인 화면이 대신 왔을 수 있습니다)") from None
    if not isinstance(data, dict):
        raise SearchError("response", "응답이 JSON 객체가 아닙니다")
    return data


# ---- 검색 쿼리 만들기 ----

# OpenTelemetry 로그 표준의 SeverityNumber 범위. 서비스마다 등급 글자가 달라도 숫자는 같다.
# (이 서버에서 확인된 값: info=9, error=17. 나머지 범위는 표준을 따른 것이다)
SEVERITY_RANGES = {
    "trace": (1, 4),
    "debug": (5, 8),
    "info": (9, 12),
    "warn": (13, 16),
    "error": (17, 20),
    "fatal": (21, 24),
}
# 이 서버에서 cart 가 "Information" 을 쓰는 것이 확인되어 넣은 별칭이다. 나머지는 흔한 이름이다.
SEVERITY_ALIASES = {"information": "info", "warning": "warn", "critical": "fatal"}
SEVERITY_NUMBER_FIELD = "severity.number"  # 가정: 숫자 타입이라 범위 검색이 된다 (실제 서버에서 확인됨)


def severity_clauses(levels: list[str]) -> list[dict[str, Any]]:
    """등급 이름들을 검색 조건 목록(OR)으로 바꾼다.

    - 아는 이름(info, warn, error ...)은 severity.number 범위로 찾는다.
    - 글자로도 함께 찾는다. severity.number 가 없는 로그나 모르는 이름(예: "notice")도 놓치지 않기 위해서다.
    """
    clauses: list[dict[str, Any]] = []
    for level in levels:
        name = SEVERITY_ALIASES.get(level, level)
        if name in SEVERITY_RANGES:
            low, high = SEVERITY_RANGES[name]
            clauses.append({"range": {SEVERITY_NUMBER_FIELD: {"gte": low, "lte": high}}})
        clauses.append({"match": {SEVERITY_FIELD: level}})  # 가정: keyword, text 타입 모두에서 동작한다
    return clauses


def build_query(
    service: str,
    start: datetime,
    end: datetime,
    severity: list[str] | str | None = None,
    keyword: str | None = None,
    limit: int = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """검색 JSON 을 만든다. 시간 범위는 start 이상, end 미만이다.

    값은 모두 JSON 칸에 넣는다 (문자열을 이어 붙여 쿼리를 만들지 않는다).
    범위 안에서 가장 최근 로그부터 limit 건을 가져온다.
    잘려서 오래된 로그가 빠져도 처음 언제 났는지 알 수 있게, 조건에 맞는 전체의 첫/마지막 시각을 같은 요청에서 집계한다.
    """
    if not service or not service.strip():
        raise ValueError("service 가 비어 있습니다")
    start_utc, end_utc = common.to_utc(start), common.to_utc(end)
    if start_utc >= end_utc:
        raise ValueError("시작 시각이 끝 시각보다 앞이어야 합니다")

    conditions: list[dict[str, Any]] = [
        {"term": {SERVICE_FIELD: service.strip()}},
        {"range": {TIME_FIELD: {"gte": common.format_time(start_utc), "lt": common.format_time(end_utc)}}},
    ]
    levels = [severity] if isinstance(severity, str) else (severity or [])
    levels = [level.strip().lower() for level in levels if level and level.strip()]
    if levels:
        conditions.append({"bool": {"should": severity_clauses(levels), "minimum_should_match": 1}})
    if keyword and keyword.strip():  # 가정: body 에서 문장 검색이 된다
        conditions.append({"match_phrase": {BODY_FIELD: keyword.strip()}})

    return {
        "size": max(1, min(int(limit), MAX_LIMIT)),
        "sort": [{TIME_FIELD: "desc"}],
        "query": {"bool": {"filter": conditions}},
        "_source": SOURCE_FIELDS,
        "aggs": {FIRST_AGG: {"min": {"field": TIME_FIELD}}, LAST_AGG: {"max": {"field": TIME_FIELD}}},
    }


# ---- 응답을 Record 로 바꾸기 ----


def body_text(body: Any) -> str:
    if body is None:
        return ""
    return body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)


def attribute(doc: dict[str, Any], field: str) -> str | None:
    """attributes 아래 값을 읽는다. 키가 "exception.message" 처럼 점이 든 한 칸이어도, 중첩 객체여도 읽는다."""
    attributes = doc.get("attributes")
    if not isinstance(attributes, dict):
        return None
    name = field.removeprefix("attributes.")
    value: Any = attributes.get(name)
    if value is None:
        value = attributes
        for part in name.split("."):
            value = value.get(part) if isinstance(value, dict) else None
    return value if isinstance(value, str) and value.strip() else None


def to_record(hit: dict[str, Any], service: str) -> s.Record | None:
    """hits 의 로그 한 건을 Record 로 바꾼다. 시간이나 _id 가 없으면 None (id 와 시각을 지어낼 수 없다)."""
    doc = hit.get("_source")
    doc_id = hit.get("_id")
    if not isinstance(doc, dict) or not isinstance(doc_id, str) or not doc_id:
        return None
    try:
        at = common.parse_time(doc[TIME_FIELD])
    except (KeyError, TypeError, ValueError):
        return None

    severity = doc.get("severity") if isinstance(doc.get("severity"), dict) else {}
    text = severity.get("text")
    level = text.lower() if isinstance(text, str) and text else "unknown"
    body = body_text(doc.get("body"))
    exception = attribute(doc, EXCEPTION_MESSAGE_FIELD)
    summary = f"[{level}] {common.clean_text(body, SUMMARY_LEN) or '(본문 없음)'}"
    flat = lambda text: " ".join(text.split())  # noqa: E731  줄바꿈 차이만 무시하고 비교한다
    if exception and flat(exception) not in flat(body):  # 본문에 이미 있으면 반복하지 않는다
        summary += f" (예외: {common.clean_text(exception, EXCEPTION_SUMMARY_LEN)})"
    return s.Record(
        id=common.make_record_id("log", service, doc_id),
        source="opensearch",
        at=at,
        summary=summary,
        raw={
            "service": service,
            "index": hit.get("_index"),
            "doc_id": doc_id,
            "severity_text": text,
            "severity_number": severity.get("number"),
            "body": body[:RAW_BODY_LEN],
            "exception_type": attribute(doc, EXCEPTION_TYPE_FIELD),
            "exception_message": exception[:RAW_BODY_LEN] if exception else None,
        },
    )


def parse_response(response: dict[str, Any], service: str) -> tuple[list[s.Record], int, int | None, bool]:
    """(오래된 순 Record 목록, 해석 못 해 뺀 건수, 조건에 맞는 전체 건수, 전체 건수가 '이상'인지)."""
    hits = response.get("hits")
    items = hits.get("hits") if isinstance(hits, dict) else None
    if not isinstance(items, list):
        raise SearchError("response", "응답에 hits.hits 가 없습니다")

    records = [record for hit in items if isinstance(hit, dict) and (record := to_record(hit, service))]
    if items and not records:
        raise SearchError("response", f"응답의 로그 {len(items)}건을 모두 해석하지 못했습니다")
    records.reverse()  # 검색은 최신순이지만 조사는 시간 순서가 편하다

    total = hits.get("total")
    if isinstance(total, dict):
        return records, len(items) - len(records), total.get("value"), total.get("relation") == "gte"
    return records, len(items) - len(records), total if isinstance(total, int) else None, False


def agg_time(response: dict[str, Any], name: str) -> datetime | None:
    """min/max 집계 값을 UTC 시각으로 바꾼다. 집계가 없거나 비었거나 모양이 다르면 None (조회 실패로 보지 않는다)."""
    aggs = response.get("aggregations")
    agg = aggs.get(name) if isinstance(aggs, dict) else None
    if not isinstance(agg, dict):
        return None
    value = agg.get("value")  # 날짜 필드의 min/max 는 1970년부터의 밀리초다
    try:
        if isinstance(value, int | float) and not isinstance(value, bool):
            return datetime.fromtimestamp(value / 1000, UTC)
        if isinstance(agg.get("value_as_string"), str):
            return common.parse_time(agg["value_as_string"])
    except (ValueError, OverflowError, OSError):
        pass
    return None


# ---- 도구 본체 ----


def get_logs(
    service: str,
    start: datetime,
    end: datetime,
    severity: list[str] | str | None = None,
    keyword: str | None = None,
    limit: int = DEFAULT_LIMIT,
    *,
    search: Search | None = None,
) -> common.ToolOutput:
    """서비스 하나의 로그를 시간 범위 안에서 조회한다.

    service   서비스 이름 (예: "frontend")
    start/end 시간대가 있는 시각. start 이상, end 미만
    severity  로그 등급 (예: ["error", "warn"]). 없으면 전체
    keyword   본문에서 찾을 문장. 없으면 전체
    limit     가져올 최대 건수 (1~100). 범위 안에서 가장 최근 것부터.
              잘렸으면 summary 에 조건에 맞는 첫/마지막 로그 시각을 함께 적는다 (처음 언제 났는지 보려고)
    search    테스트용. 검색 JSON 을 받아 응답을 돌려주는 함수. 없으면 환경 변수의 실제 서버를 쓴다

    잘못된 입력(시간대 없음, 시작이 끝보다 늦음)은 ValueError 다.
    서버 문제는 예외 대신 status="error" 로 돌려주고, 기록이 없는 것(status="empty")과 구분한다.
    """
    body = build_query(service, start, end, severity, keyword, limit)
    service = service.strip()
    period = f"UTC {common.format_time(start)} ~ {common.format_time(end)}"
    try:
        if search is None:
            config = Config.from_env()  # 설정이 없으면 SearchError("config")
            search = lambda query: http_search(config, query)  # noqa: E731
        response = search(body)
        records, skipped, total, total_is_lower_bound = parse_response(response, service)
    except SearchError as error:
        return common.ToolOutput(
            status="error",
            error_kind=error.kind,
            summary=f"로그를 조회하지 못했다 ({error.message}). 기록이 있는지 없는지 알 수 없다",
        )

    if not records:
        return common.ToolOutput(
            status="empty",
            summary=(
                f"{service} 로그 0건 ({period}). 조회는 됐지만 조건에 맞는 기록이 없다. "
                "정상이라는 뜻이 아니라 확인하지 못했다는 뜻이다 (서비스 이름이나 시간 범위도 확인할 것)"
            ),
        )

    counts = Counter(str(r.raw["severity_text"] or "unknown").lower() for r in records)
    levels = ", ".join(f"{name} {count}" for name, count in counts.items())
    summary = f"{service} 로그 {len(records)}건 ({period}; {levels})"
    truncated = total is not None and total > len(records)
    if truncated:
        summary += f". 조건에 맞는 전체는 {total}건{' 이상' if total_is_lower_bound else ''}이고 최근 것만 가져왔다"
    first, last = agg_time(response, FIRST_AGG), agg_time(response, LAST_AGG)
    if first and last and (truncated or total is None):
        summary += f". 조건에 맞는 첫 로그는 {common.format_time(first)}, 마지막 로그는 {common.format_time(last)}"
    if skipped:
        summary += f". 시각이나 id 가 없어 {skipped}건은 제외했다"
    lines = [f"{common.format_time(r.at)} {r.summary}" for r in records]
    return common.ToolOutput(status="ok", summary=summary, records=records, chart=s.LogChart(lines=lines))

"""Prometheus 지표 조회 도구. 읽기 전용(GET /api/v1/query, /api/v1/query_range 두 가지만 부른다).

- query_instant: 한 시점의 값 (현재 값). PromQL 한 줄을 넘기면 시계열마다 Record 하나를 돌려준다.
- query_range:   시간 구간의 값. 시계열마다 Record 하나(통계 + 점 목록)를 돌려준다.

[실시간과 녹화 재생을 같은 함수로]
  두 함수는 `fetch(경로, 파라미터) -> 응답 JSON` 함수를 받는다. 주지 않으면 환경 변수의 실제 서버로 보내고,
  녹화 재생은 같은 모양의 함수를 넘기면 된다. 녹화 파일 모양은 팀과 정해야 해서 여기서는 정하지 않았다.
  재생 쪽이 같은 요청을 알아볼 수 있게 (경로, 파라미터)는 같은 입력이면 항상 같은 값이 되게 만든다.

[환경 변수] 값은 .env 에만 두고 커밋하지 않는다.
  PROMETHEUS_URL       필수. Prometheus 주소 (예: http://localhost:9090). 뒤에 /api/v1/... 이 붙는다
  PROMETHEUS_TIMEOUT   선택. 기다리는 시간(초). 기본 10
  PROMETHEUS_TOKEN     선택. 있으면 "Authorization: Bearer ..." 로 보낸다
  PROMETHEUS_USER, PROMETHEUS_PASSWORD   선택. 있으면 Basic 인증으로 보낸다
  ⚠ 실제 서버의 접속 주소와 인증은 서버가 꺼져 있어 확인하지 못했다. 위는 가정이다.

[확인된 것 / 가정]
  Prometheus 공식 HTTP API 형식(응답의 status, data.resultType, data.result)을 따른다. 실서버에서는 아직 확인하지 못했다.
  어떤 지표 이름이 있는지는 모른다. 지표 이름은 코드에 정해 두지 않고 호출하는 쪽이 PromQL 로 넘긴다.
"""

import base64
import hashlib
import http.client
import json
import math
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import schemas as s
from tools import common

MAX_RESPONSE_BYTES = 5_000_000
MAX_SERIES = 50  # AI 에게 한 번에 너무 많은 시계열이 가지 않게 막는다
MAX_POINTS = 500  # 구간 조회에서 시계열 하나의 최대 점 수. (끝-시작)/step 이 넘으면 step 을 키워야 한다
QUERY_LEN = 2000

Fetch = Callable[[str, dict[str, str]], dict[str, Any]]  # (API 경로, 파라미터) -> 응답 JSON


class QueryError(Exception):
    """조회하지 못했을 때. kind 로 원인을 구분한다 (common.ErrorKind)."""

    def __init__(self, kind: common.ErrorKind, message: str):
        super().__init__(message)
        self.kind: common.ErrorKind = kind
        self.message = message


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
        url = os.getenv("PROMETHEUS_URL", "").strip()
        if not url:
            raise QueryError("config", "PROMETHEUS_URL 환경 변수가 없습니다")
        if not url.startswith(("http://", "https://")):
            raise QueryError("config", "PROMETHEUS_URL 은 http:// 또는 https:// 로 시작해야 합니다")
        try:
            timeout = float(os.getenv("PROMETHEUS_TIMEOUT", "10"))
        except ValueError:
            raise QueryError("config", "PROMETHEUS_TIMEOUT 은 숫자여야 합니다") from None
        return cls(
            url=url,
            timeout=timeout,
            user=os.getenv("PROMETHEUS_USER") or None,
            password=os.getenv("PROMETHEUS_PASSWORD") or None,
            token=os.getenv("PROMETHEUS_TOKEN") or None,
        )

    def headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        elif self.user and self.password is not None:
            headers["Authorization"] = "Basic " + base64.b64encode(f"{self.user}:{self.password}".encode()).decode()
        return headers


def error_text(raw: bytes) -> str:
    """오류 응답 본문에서 사람이 읽을 부분만 뽑는다 (Prometheus 의 errorType, error 또는 쿠버네티스의 message)."""
    text = raw.decode("utf-8", "replace")
    try:
        body = json.loads(text)
        if isinstance(body, dict):
            text = ": ".join(str(p) for p in (body.get("errorType"), body.get("error") or body.get("message")) if p) or text
    except ValueError:
        pass
    return common.clean_text(text, 200)


def http_fetch(config: Config, path: str, params: dict[str, str]) -> dict[str, Any]:
    """Prometheus 에 GET <주소><경로>?<파라미터> 를 보내고 응답 JSON 을 돌려준다."""
    request = urllib.request.Request(
        f"{config.url.rstrip('/')}{path}?{urllib.parse.urlencode(params)}", headers=config.headers(), method="GET"
    )
    try:
        with urllib.request.urlopen(request, timeout=config.timeout) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as error:  # URLError 의 하위 종류라서 먼저 잡는다
        with error:
            detail = error_text(error.read(500))
        raise QueryError("http", f"Prometheus 가 오류로 답했습니다 (HTTP {error.code}) {detail}") from None
    except (urllib.error.URLError, http.client.HTTPException, OSError) as error:
        reason = getattr(error, "reason", error)
        raise QueryError("connection", f"Prometheus 에 연결하지 못했습니다 ({type(reason).__name__})") from None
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


def check_query(query: str) -> str:
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query(PromQL)가 비어 있습니다")
    if len(query) > QUERY_LEN:
        raise ValueError(f"query 가 너무 깁니다 ({QUERY_LEN}자 이하)")
    return query.strip()


def seconds_text(seconds: float) -> str:
    return str(int(seconds)) if float(seconds).is_integer() else str(float(seconds))


def instant_request(query: str, at: datetime | None) -> tuple[str, dict[str, str]]:
    """at 이 없으면 time 을 보내지 않아 서버의 '지금'을 쓴다. (녹화 재생에서는 at 을 직접 넣어야 같은 요청이 된다)"""
    params = {"query": check_query(query)}
    if at is not None:
        params["time"] = common.format_time(at)
    return "/api/v1/query", params


def range_request(
    query: str, start: datetime, end: datetime, step: timedelta | float
) -> tuple[str, dict[str, str]]:
    start_utc, end_utc = common.to_utc(start), common.to_utc(end)
    if start_utc >= end_utc:
        raise ValueError("시작 시각이 끝 시각보다 앞이어야 합니다")
    seconds = step.total_seconds() if isinstance(step, timedelta) else float(step)
    if not seconds > 0:
        raise ValueError("step 은 0보다 커야 합니다")
    if (end_utc - start_utc).total_seconds() / seconds + 1 > MAX_POINTS:
        raise ValueError(f"점이 {MAX_POINTS}개를 넘습니다. step 을 더 크게 하거나 구간을 줄여 주세요")
    return "/api/v1/query_range", {
        "query": check_query(query),
        "start": common.format_time(start_utc),
        "end": common.format_time(end_utc),
        "step": seconds_text(seconds),
    }


# ---- 응답 읽기 ----


def parse_number(text: Any) -> tuple[float | None, str]:
    """"1.5" -> (1.5, "1.5"), "NaN" 이나 "+Inf" -> (None, "NaN"). 값은 문자열로 온다."""
    raw = str(text)
    try:
        value = float(raw)
    except ValueError:
        return None, raw
    return (value if math.isfinite(value) else None), raw


def parse_sample(cell: Any) -> tuple[datetime, float | None, str]:
    """[시각(초), "값"] 한 쌍을 읽는다."""
    if not (isinstance(cell, list) and len(cell) == 2 and isinstance(cell[0], (int, float))):
        raise QueryError("response", "응답의 값 형식이 [시각, 값] 이 아닙니다")
    try:
        at = datetime.fromtimestamp(cell[0], UTC)
    except (ValueError, OverflowError, OSError):
        raise QueryError("response", "응답의 시각을 읽지 못했습니다") from None
    return (at, *parse_number(cell[1]))


def parse_envelope(response: dict[str, Any]) -> tuple[str, Any, list[str]]:
    """(resultType, result, warnings). status 가 success 가 아니면 오류다."""
    if response.get("status") != "success":
        detail = common.clean_text(f"{response.get('errorType', '')} {response.get('error', '')}".strip() or "status 가 success 가 아님", 200)
        raise QueryError("response", f"Prometheus 응답이 성공이 아닙니다 ({detail})")
    data = response.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("resultType"), str) or "result" not in data:
        raise QueryError("response", "응답에 data.resultType 또는 data.result 가 없습니다")
    warnings = [str(w) for w in response.get("warnings") or [] if w]
    return data["resultType"], data["result"], warnings


def as_series(result_type: str, result: Any, expected: str) -> list[dict[str, Any]]:
    """응답을 [{"metric": {...}, "value" 또는 "values": ...}] 목록으로 맞춘다. 기대한 형식이 아니면 오류다."""
    if expected == "vector" and result_type == "scalar":  # 쿼리가 숫자 하나로 계산되는 경우
        return [{"metric": {}, "value": result}]
    if result_type != expected:
        raise QueryError("response", f"지원하지 않는 결과 형식입니다 ({result_type}). 기대한 형식은 {expected} 입니다")
    if not isinstance(result, list) or not all(isinstance(x, dict) and isinstance(x.get("metric", {}), dict) for x in result):
        raise QueryError("response", "응답의 data.result 모양이 예상과 다릅니다")
    return result


def series_label(metric: dict[str, Any], query: str) -> str:
    name = metric.get("__name__")
    labels = ", ".join(f'{key}="{value}"' for key, value in sorted(metric.items()) if key != "__name__")
    if name:
        return f"{name}{{{labels}}}" if labels else str(name)
    return f"{{{labels}}}" if labels else common.clean_text(query, 60)


def make_id(query: str, metric: dict[str, Any], when: datetime, *extra: str) -> str:
    """기록 id. 같은 (쿼리, 라벨, 시각/구간)이면 항상 같다. 예: metric-http-requests-total-1405-3fa9c1

    지표 이름은 정해 둔 것이 없어서, 응답에 온 __name__ 라벨을 쓰고 없으면 "query" 로 쓴다. 이 형식은 제안이다.
    """
    key = json.dumps([query, sorted(metric.items()), common.format_time(when), *extra], ensure_ascii=False)
    digest = hashlib.sha1(key.encode()).hexdigest()[:6]
    slug = re.sub(r"[^a-z0-9]+", "-", str(metric.get("__name__", "")).lower()).strip("-")[:30] or "query"
    return common.make_record_id("metric", slug, f"{when.strftime('%H%M')}-{digest}")


def fmt(value: float | None, text: str = "") -> str:
    return f"{value:.4g}" if value is not None else (text or "-")


# ---- 도구 본체 ----


def failed(error: QueryError) -> common.ToolOutput:
    return common.ToolOutput(
        status="error",
        error_kind=error.kind,
        summary=f"지표를 조회하지 못했다 ({error.message}). 값이 있는지 없는지 알 수 없다",
    )


def empty(query: str, when: str) -> common.ToolOutput:
    return common.ToolOutput(
        status="empty",
        summary=(
            f"결과 없음 ({when}; 쿼리 {common.clean_text(query, 80)!r}). 조회는 됐지만 해당하는 시계열이 없다. "
            "정상이라는 뜻이 아니라 확인하지 못했다는 뜻이다 (지표 이름, 라벨, 시간 범위를 확인할 것)"
        ),
    )


def finish(records: list[s.Record], total: int, warnings: list[str], chart: s.Chart | None) -> common.ToolOutput:
    if len(records) == 1:
        summary = records[0].summary
    else:
        summary = f"시계열 {total}개. " + "; ".join(r.summary for r in records[:3]) + (f" 외 {total - 3}개" if total > 3 else "")
    if total > len(records):
        summary += f". 상위 {MAX_SERIES}개만 가져왔다"
    if warnings:
        summary += f". Prometheus 경고: {common.clean_text('; '.join(warnings), 150)}"
    return common.ToolOutput(status="ok", summary=summary, records=records, chart=chart)


def query_instant(query: str, at: datetime | None = None, *, fetch: Fetch | None = None) -> common.ToolOutput:
    """PromQL 한 줄을 한 시점에서 계산한 값을 가져온다. at 이 없으면 서버의 지금 시각이다.

    Record 는 시계열마다 하나다. 시각(at)은 응답의 값이 가진 시각이고, raw 에 query, labels, value 가 들어 있다.
    값이 NaN, Inf 면 raw["value"] 는 None 이고 원래 글자는 raw["value_text"] 에 있다.
    잘못된 입력(빈 쿼리, 시간대 없음)은 ValueError 다. 서버 문제는 status="error", 결과가 없으면 status="empty" 다.
    """
    path, params = instant_request(query, at)
    query = params["query"]
    when = f"UTC {params['time']}" if "time" in params else "서버의 현재 시각"
    try:
        result_type, result, warnings = parse_envelope(resolve_fetch(fetch)(path, params))
        series = as_series(result_type, result, "vector")
        records = []
        for item in series[:MAX_SERIES]:
            at_sample, value, text = parse_sample(item.get("value"))
            metric = {str(k): str(v) for k, v in item.get("metric", {}).items()}
            records.append(s.Record(
                id=make_id(query, metric, at_sample),
                source="prometheus",
                at=at_sample,
                summary=common.clean_text(f"{series_label(metric, query)} = {text}", 200),
                raw={"query": query, "labels": metric, "value": value, "value_text": text,
                     "time": common.format_time(at_sample)},
            ))
    except QueryError as error:
        return failed(error)
    return finish(records, len(series), warnings, None) if records else empty(query, when)


def query_range(
    query: str, start: datetime, end: datetime, step: timedelta | float, *, fetch: Fetch | None = None
) -> common.ToolOutput:
    """PromQL 한 줄을 시간 구간에서 step 간격으로 계산한 값들을 가져온다. 시작 이상, 끝 이하다(Prometheus 규격).

    step 은 timedelta 또는 초. 점이 500개를 넘으면 ValueError 라서 step 을 키워야 한다.
    Record 는 시계열마다 하나다. 요약에는 처음, 마지막, 최소, 최대, 평균이 있고 raw["points"] 에 점 목록이 있다.
    시계열이 하나일 때만 chart(SparkChart) 를 만든다.
    """
    path, params = range_request(query, start, end, step)
    query = params["query"]
    when = f"UTC {params['start']} ~ {params['end']}, step {params['step']}초"
    try:
        result_type, result, warnings = parse_envelope(resolve_fetch(fetch)(path, params))
        series = as_series(result_type, result, "matrix")
        records, sparks = [], []
        for item in series[:MAX_SERIES]:
            cells = item.get("values")
            if not isinstance(cells, list) or not cells:
                raise QueryError("response", "응답의 시계열에 values 가 없습니다")
            samples = [parse_sample(cell) for cell in cells]
            metric = {str(k): str(v) for k, v in item.get("metric", {}).items()}
            numbers = [v for _, v, _ in samples if v is not None]
            stats = ({"first": numbers[0], "last": numbers[-1], "min": min(numbers), "max": max(numbers),
                      "avg": sum(numbers) / len(numbers)} if numbers else {})
            detail = (f"{len(samples)}점, 처음 {fmt(*samples[0][1:])} → 마지막 {fmt(*samples[-1][1:])}, "
                      f"최소 {fmt(stats['min'])}, 최대 {fmt(stats['max'])}, 평균 {fmt(stats['avg'])}"
                      if numbers else f"{len(samples)}점, 모두 숫자가 아닌 값")
            records.append(s.Record(
                id=make_id(query, metric, common.to_utc(end), params["start"], params["step"]),
                source="prometheus",
                at=samples[-1][0],
                summary=common.clean_text(f"{series_label(metric, query)}: {detail}", 300),
                raw={"query": query, "labels": metric, "start": params["start"], "end": params["end"],
                     "step_seconds": float(params["step"]), "stats": stats,
                     "points": [[common.format_time(at), value, text] for at, value, text in samples]},
            ))
            sparks.append((series_label(metric, query), numbers))
    except QueryError as error:
        return failed(error)
    if not records:
        return empty(query, when)
    chart = s.SparkChart(label=sparks[0][0], points=sparks[0][1]) if len(series) == 1 and sparks[0][1] else None
    return finish(records, len(series), warnings, chart)

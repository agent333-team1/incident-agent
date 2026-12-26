"""녹화 재생: 녹화해 둔 장애 묶음(eval/backdata/<시나리오>/<켠 시각>/)으로 조회 도구가 답하게 한다 (이슈 #20).

쓰는 법
    box = Toolbox(defaults={"namespace": "otel-demo"}, fetchers=replay.fetchers(folder))
    alert, scope = replay.start(folder)
  조회 도구와 에이전트 코드는 바꾸지 않는다. 도구마다 있는 "가져오기 함수" 자리(get_logs 의 search,
  Prometheus·Jaeger·쿠버네티스의 fetch)에 녹화 파일에서 답하는 함수를 끼운다.

[읽는 파일] logs.json, metrics.json, traces.json (각각 .gz 로 압축), alert.json 만 읽는다.
  answer.json(정답)과 case_card 는 읽지 않는다. 에이전트가 정답을 보면 안 되기 때문이다 (README 의 규칙).

[녹화에 없어서 답할 수 없는 것] 지어내지 않고, 실제 서버와 같은 모양의 "없음" 또는 "실패"로 답한다.
  로그       경고(warn) 이상만 녹화됐다. info 이하를 찾으면 결과 없음이 된다
  지표       서비스별 요청 수(rps), 에러율(error_ratio), p95 응답 시간(p95_ms) 세 가지를 30초 간격으로만 녹화했다.
             AI 가 쓴 PromQL 이 이 셋 중 하나로 읽히면 서비스별로 답하고, 아니면 Prometheus 오류로 답한다.
             서비스·span_kind·status_code 말고 다른 라벨(span_name 등)로 거르면 녹화에 없는 값이라 오류로 답한다.
             서비스 말고 다른 라벨로 묶으면(by span_name 등) 서비스별로 답하고 경고(warnings)에 그렇게 적는다.
  트레이스   서비스마다 에러 트레이스 15개, 느린 트레이스 15개만 녹화했다. 그 안에서만 찾는다.
  쿠버네티스 녹화하지 않았다. 항상 조회 실패로 답한다.
"""

import gzip
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import cached_property
from pathlib import Path
from typing import Any

import schemas as s
from tools import common, kubernetes, opensearch

NOTE = "녹화 재생"
LOOKBACK = timedelta(minutes=15)  # 조사 범위: 첫 경보 15분 전 ~ 1분 뒤 (의존성 담당의 scope_for 와 같은 규칙)
AFTER = timedelta(minutes=1)
INSTANT_WINDOW = timedelta(minutes=2)  # 한 시점 조회는 이 안의 가장 가까운 앞쪽 점으로 답한다
STATUS_ERROR = 2  # OTLP status.code 의 ERROR
ALLOWED_SELECTOR_LABELS = {"service_name", "span_kind", "status_code"}
ALLOWED_GROUP_LABELS = {"service_name", "le"}


def read_json(path: Path) -> Any:
    """묶음 파일 하나. 큰 파일(logs·metrics·traces)은 <이름>.gz 로 압축돼 있어 그쪽을 먼저 본다."""
    packed = path.with_name(path.name + ".gz")
    if packed.exists():
        return json.loads(gzip.decompress(packed.read_bytes()).decode("utf-8"))
    return json.loads(path.read_text(encoding="utf-8"))


def to_dt(text: str) -> datetime:
    return common.parse_time(text.replace("Z", "+00:00"))


@dataclass
class Bundle:
    """녹화 묶음 폴더 하나. 파일은 처음 쓸 때 읽는다 (트레이스 파일이 커서)."""

    folder: Path

    def __post_init__(self) -> None:
        self.folder = Path(self.folder)
        if not self.folder.is_dir():
            raise FileNotFoundError(f"녹화 묶음 폴더가 없습니다: {self.folder}")

    @cached_property
    def logs(self) -> list[dict[str, Any]]:
        return read_json(self.folder / "logs.json")["hits"]

    @cached_property
    def metrics(self) -> dict[str, list[dict[str, Any]]]:
        return read_json(self.folder / "metrics.json")["services"]

    @cached_property
    def traces(self) -> dict[str, dict[str, Any]]:
        """trace_id -> Jaeger v1 모양 트레이스. 서비스마다 녹화된 에러·느린 트레이스를 모아 겹치는 것은 하나로 둔다."""
        out: dict[str, dict[str, Any]] = {}
        for group in read_json(self.folder / "traces.json")["services"].values():
            for item in [*group.get("error_traces", []), *group.get("slowest_traces", [])]:
                trace_id = str(item.get("trace_id", "")).lower()
                if item.get("spans_raw") and trace_id not in out:
                    out[trace_id] = to_v1_trace(item["spans_raw"])
        return out

    @cached_property
    def alerts(self) -> list[dict[str, Any]]:
        return read_json(self.folder / "alert.json").get("alerts") or []


# ---- 조사 시작 ----


def start(folder: str | Path) -> tuple[s.Alert, s.Scope]:
    """녹화의 첫 감시 경보로 조사 알림과 조사 범위를 만든다. 경보가 없으면(장애 아님 묶음 등) ValueError."""
    bundle = Bundle(Path(folder))
    if not bundle.alerts:
        raise ValueError(f"{bundle.folder} 에는 감시 경보가 없습니다")
    first = min(bundle.alerts, key=lambda a: a["at"])
    fired = to_dt(first["at"])
    alert = s.Alert(source="replay", service=first["service"], rule=first["rule"], value=NOTE, fired_at=fired)
    return alert, s.Scope(start=fired - LOOKBACK, end=fired + AFTER, targets=[first["service"]])


def fetchers(folder: str | Path) -> dict[str, Callable]:
    """Toolbox(fetchers=...) 에 넣을 가져오기 함수들."""
    bundle = Bundle(Path(folder))
    return {
        "opensearch": lambda body: search_logs(bundle, body),
        "prometheus": lambda path, params: fetch_metrics(bundle, path, params),
        "jaeger": lambda path, params: fetch_traces(bundle, path, params),
        "kubernetes": fetch_kubernetes,
    }


# ---- 로그 (OpenSearch _search 흉내) ----


def conditions_of(body: dict[str, Any]) -> list[dict[str, Any]]:
    return body.get("query", {}).get("bool", {}).get("filter", [])


def severity_ok(doc: dict[str, Any], clauses: list[dict[str, Any]]) -> bool:
    severity = doc.get("severity") or {}
    number, text = severity.get("number"), str(severity.get("text") or "").lower()
    for clause in clauses:
        if "range" in clause:
            r = clause["range"][opensearch.SEVERITY_NUMBER_FIELD]
            if isinstance(number, int) and r["gte"] <= number <= r["lte"]:
                return True
        elif "match" in clause and text == str(clause["match"][opensearch.SEVERITY_FIELD]).lower():
            return True
    return False


def log_matches(doc: dict[str, Any], conditions: list[dict[str, Any]]) -> bool:
    at = to_dt(doc[opensearch.TIME_FIELD])
    for c in conditions:
        if "term" in c and (doc.get("resource") or {}).get("service.name") != c["term"][opensearch.SERVICE_FIELD]:
            return False
        if "range" in c:
            r = c["range"][opensearch.TIME_FIELD]
            if not to_dt(r["gte"]) <= at < to_dt(r["lt"]):
                return False
        if "bool" in c and not severity_ok(doc, c["bool"]["should"]):
            return False
        if "match_phrase" in c:
            phrase = str(c["match_phrase"][opensearch.BODY_FIELD]).lower()
            if phrase not in opensearch.body_text(doc.get("body")).lower():
                return False
    return True


def search_logs(bundle: Bundle, body: dict[str, Any]) -> dict[str, Any]:
    conditions = conditions_of(body)
    found = [h for h in bundle.logs if log_matches(h, conditions)]
    found.sort(key=lambda h: to_dt(h[opensearch.TIME_FIELD]), reverse=True)  # 최신순 (실제 검색과 같게)
    millis = [to_dt(h[opensearch.TIME_FIELD]).timestamp() * 1000 for h in found]
    hits = [{"_index": h.get("_index"), "_id": h.get("_id"),
             "_source": {k: v for k, v in h.items() if k not in ("_index", "_id")}} for h in found[:body.get("size", 10)]]
    return {
        "hits": {"total": {"value": len(found), "relation": "eq"}, "hits": hits},
        "aggregations": {opensearch.FIRST_AGG: {"value": min(millis) if millis else None},
                         opensearch.LAST_AGG: {"value": max(millis) if millis else None}},
    }


# ---- 지표 (Prometheus /api/v1/query, /api/v1/query_range 흉내) ----


def prom_error(message: str) -> dict[str, Any]:
    return {"status": "error", "errorType": "replay", "error": f"{NOTE}: {message}"}


def classify(query: str) -> str | None:
    """PromQL 이 녹화된 세 값 중 무엇인지. 읽을 수 없으면 None."""
    q = re.sub(r"\s+", "", query)
    if "duration_milliseconds_bucket" in q and "histogram_quantile(0.95" in q:
        return "p95_ms"
    if "calls_total" in q and "rate(" in q:
        errors = 'status_code="STATUS_CODE_ERROR"' in q
        if errors and "/" in q:
            return "error_ratio"
        if errors:
            return "errors_rps"
        if "/" not in q:
            return "rps"
    return None


def selector_labels(query: str) -> dict[str, tuple[str, str]]:
    """{라벨: (연산자, 값)}. 중괄호 안의 조건을 모두 모은다."""
    out = {}
    for body in re.findall(r"\{([^}]*)\}", query):
        for name, op, value in re.findall(r'(\w+)\s*(=~|!~|!=|=)\s*"([^"]*)"', body):
            out[name] = (op, value)
    return out


def group_labels(query: str) -> set[str]:
    return {label.strip() for found in re.findall(r"\bby\s*\(([^)]*)\)", query) for label in found.split(",") if label.strip()}


def services_for(bundle: Bundle, labels: dict[str, tuple[str, str]]) -> list[str]:
    names = sorted(bundle.metrics)
    if "service_name" not in labels:
        return names
    op, value = labels["service_name"]
    match = {"=": lambda n: n == value, "!=": lambda n: n != value,
             "=~": lambda n: re.fullmatch(value, n) is not None, "!~": lambda n: re.fullmatch(value, n) is None}[op]
    return [n for n in names if match(n)]


def point_value(point: dict[str, Any], kind: str) -> float | None:
    if kind == "errors_rps":
        rps, ratio = point.get("rps"), point.get("error_ratio")
        return rps * ratio if rps is not None and ratio is not None else None
    return point.get(kind)


def fetch_metrics(bundle: Bundle, path: str, params: dict[str, str]) -> dict[str, Any]:
    query = params.get("query", "")
    kind = classify(query)
    if kind is None:
        return prom_error("이 지표는 녹화에 없다. 서비스별 요청 수, 에러율, p95 응답 시간"
                          "(traces_span_metrics_calls_total, traces_span_metrics_duration_milliseconds_bucket)만 있다")
    labels = selector_labels(query)
    if extra := sorted(set(labels) - ALLOWED_SELECTOR_LABELS):
        return prom_error(f"{', '.join(extra)} 라벨로 거른 값은 녹화에 없다. 서비스별 합계만 있다")
    warnings = []
    if extra := sorted(group_labels(query) - ALLOWED_GROUP_LABELS):
        warnings.append(f"{NOTE}: {', '.join(extra)} 별 값은 녹화에 없어 서비스별로 답했다")
    result = []
    for name in services_for(bundle, labels):
        points = [(to_dt(p["t"]), v) for p in bundle.metrics[name] if (v := point_value(p, kind)) is not None]
        if path.endswith("/query_range"):
            lo, hi = to_dt(params["start"]), to_dt(params["end"])
            values = [[t.timestamp(), repr(float(v))] for t, v in points if lo <= t <= hi]
            if values:
                result.append({"metric": {"service_name": name}, "values": values})
        else:
            at = to_dt(params["time"]) if params.get("time") else max((t for t, _ in points), default=None)
            before = [(t, v) for t, v in points if at and at - INSTANT_WINDOW <= t <= at]
            if before:
                t, v = before[-1]
                result.append({"metric": {"service_name": name}, "value": [t.timestamp(), repr(float(v))]})
    data = {"resultType": "matrix" if path.endswith("/query_range") else "vector", "result": result}
    return {"status": "success", "data": data, **({"warnings": warnings} if warnings else {})}


# ---- 트레이스 (Jaeger /api/traces 흉내, 녹화의 v3(OTLP) 모양을 v1 으로 바꾼다) ----


def attr_value(value: dict[str, Any]) -> Any:
    for key in ("stringValue", "boolValue", "intValue", "doubleValue"):
        if key in value:
            return value[key]
    return json.dumps(value, ensure_ascii=False)


def to_tags(attributes: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    return [{"key": a["key"], "value": attr_value(a.get("value") or {})} for a in attributes or [] if "key" in a]


def to_v1_trace(spans_raw: list[dict[str, Any]]) -> dict[str, Any]:
    """OTLP span 목록을 Jaeger UI API(v1) 트레이스 하나로. 실제 Jaeger 처럼 ERROR 상태는 error=true 와
    otel.status_code, 상태 메시지는 otel.status_description 태그로, events 는 logs 로 옮긴다."""
    processes: dict[str, dict[str, Any]] = {}
    pid_of: dict[str, str] = {}
    spans = []
    for raw in spans_raw:
        service = raw.get("_service") or "unknown"
        pid = pid_of.setdefault(service, f"p{len(pid_of) + 1}")
        processes[pid] = {"serviceName": service, "tags": []}
        tags = to_tags(raw.get("attributes"))
        status = raw.get("status") or {}
        if status.get("code") == STATUS_ERROR:
            tags += [{"key": "error", "value": True}, {"key": "otel.status_code", "value": "ERROR"}]
        if status.get("message"):
            tags.append({"key": "otel.status_description", "value": status["message"]})
        start_ns, end_ns = int(raw["startTimeUnixNano"]), int(raw["endTimeUnixNano"])
        spans.append({
            "traceID": raw["traceId"].lower(), "spanID": raw["spanId"], "operationName": raw.get("name") or "",
            "references": [{"refType": "CHILD_OF", "traceID": raw["traceId"].lower(), "spanID": raw["parentSpanId"]}]
            if raw.get("parentSpanId") else [],
            "startTime": start_ns // 1000, "duration": max(0, end_ns - start_ns) // 1000, "tags": tags,
            "logs": [{"timestamp": int(e.get("timeUnixNano", 0)) // 1000, "fields": to_tags(e.get("attributes"))
                      + [{"key": "event", "value": e.get("name")}]} for e in raw.get("events") or []],
            "processID": pid,
        })
    return {"traceID": spans[0]["traceID"], "spans": spans, "processes": processes}


def trace_has(trace: dict[str, Any], service: str) -> bool:
    return any(p["serviceName"] == service for p in trace["processes"].values())


def trace_failed(trace: dict[str, Any]) -> bool:
    return any(t["key"] == "error" and t["value"] is True for sp in trace["spans"] for t in sp["tags"])


def trace_start(trace: dict[str, Any]) -> int:
    return min(sp["startTime"] for sp in trace["spans"])


def fetch_traces(bundle: Bundle, path: str, params: dict[str, str]) -> dict[str, Any]:
    if path.startswith("/api/traces/"):
        trace = bundle.traces.get(path.rsplit("/", 1)[1].lower())
        return {"data": [trace] if trace else []}
    lo, hi = int(params["start"]), int(params["end"])
    found = [t for t in bundle.traces.values()
             if trace_has(t, params["service"]) and lo <= trace_start(t) <= hi
             and (not params.get("tags") or trace_failed(t))]
    found.sort(key=trace_start, reverse=True)  # 최신순 (실제 Jaeger 와 같게. 도구가 다시 정렬한다)
    return {"data": found[:int(params.get("limit", 20))]}


# ---- 쿠버네티스 (녹화 없음) ----


def fetch_kubernetes(path: str, params: dict[str, str]) -> dict[str, Any]:
    raise kubernetes.QueryError("config", f"{NOTE}: 쿠버네티스 기록은 녹화하지 않아 볼 수 없다")

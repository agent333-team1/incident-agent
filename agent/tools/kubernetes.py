"""Kubernetes 조회 도구. 읽기 전용(GET 목록 조회 두 가지만 부른다).

- get_events:     네임스페이스의 이벤트를 시간 범위(와 파드)로 조회한다. 이벤트마다 Record 하나.
- get_pod_status: 파드의 현재 상태(재시작 횟수, 마지막 종료 이유 등)를 조회한다. 파드마다 Record 하나.

[왜 도구가 둘인가] 이벤트만으로는 알 수 없는 것이 있다.
  - 재시작 횟수, 마지막 종료 이유(OOMKilled 등), 종료 코드는 이벤트가 아니라 파드 상태(containerStatuses)에 있다.
    이벤트에는 BackOff, Killing, Unhealthy 같은 결과만 남는다.
  - 이벤트는 서버 설정에 따라 보통 1시간쯤 뒤 사라진다 (kube-apiserver 기본값이 1시간, 이 서버의 설정은 확인하지 못했다).
    그래서 이벤트가 비어 있어도 "문제가 없었다"가 아니라 "확인하지 못했다"이다.
  - CPU, 메모리 사용량은 쿠버네티스 API 가 아니라 Prometheus 같은 지표에서 본다.

[실시간과 녹화 재생을 같은 함수로]
  두 함수는 `fetch(경로, 파라미터) -> 응답 JSON` 함수를 받는다 (prometheus.py, jaeger.py 와 같은 방식).
  주지 않으면 환경 변수의 실제 서버로 보내고, 녹화 재생은 같은 모양의 함수를 넘기면 된다.
  녹화 파일 모양은 팀과 정해야 해서 여기서는 정하지 않았다. 같은 입력이면 (경로, 파라미터)도 항상 같다.

[환경 변수] 값은 .env 에만 두고 커밋하지 않는다.
  KUBERNETES_URL      필수. API 서버 주소. 경로 앞부분(/api/v1/...)이 이 뒤에 붙는다
                      (이 서버에서는 Headlamp 프록시 .../headlamp/clusters/main 으로 확인됨)
  KUBERNETES_TIMEOUT  선택. 기다리는 시간(초). 기본 10
  KUBERNETES_TOKEN    선택. 있으면 "Authorization: Bearer ..." 로 보낸다
  KUBERNETES_USER, KUBERNETES_PASSWORD   선택. 있으면 Basic 인증으로 보낸다 (이 서버의 프록시는 Basic 인증이다)

[형식] 쿠버네티스 core/v1 의 Event, Pod 목록 응답(items)을 따른다. 이벤트 시각은 마지막 발생 시각
  (series.lastObservedTime, lastTimestamp, eventTime 순)이고, 시간 범위는 그 시각이 start 이상 end 미만인 것이다.
"""

import base64
import hashlib
import http.client
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import schemas as s
from tools import common

MAX_RESPONSE_BYTES = 10_000_000
MAX_EVENTS = 100  # 가장 최근 것부터 이만큼만 돌려준다
MAX_PODS = 100
NAMESPACE = re.compile(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")
POD_NAME = re.compile(r"^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$")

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
        url = os.getenv("KUBERNETES_URL", "").strip()
        if not url:
            raise QueryError("config", "KUBERNETES_URL 환경 변수가 없습니다")
        if not url.startswith(("http://", "https://")):
            raise QueryError("config", "KUBERNETES_URL 은 http:// 또는 https:// 로 시작해야 합니다")
        try:
            timeout = float(os.getenv("KUBERNETES_TIMEOUT", "10"))
        except ValueError:
            raise QueryError("config", "KUBERNETES_TIMEOUT 은 숫자여야 합니다") from None
        return cls(url=url, timeout=timeout, user=os.getenv("KUBERNETES_USER") or None,
                   password=os.getenv("KUBERNETES_PASSWORD") or None, token=os.getenv("KUBERNETES_TOKEN") or None)

    def headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        elif self.user and self.password is not None:
            headers["Authorization"] = "Basic " + base64.b64encode(f"{self.user}:{self.password}".encode()).decode()
        return headers


def error_text(raw: bytes) -> str:
    """오류 응답 본문에서 사람이 읽을 부분만 뽑는다 (쿠버네티스 Status 의 message)."""
    text = raw.decode("utf-8", "replace")
    try:
        body = json.loads(text)
        if isinstance(body, dict):
            text = str(body.get("message") or body.get("error") or text)
    except ValueError:
        pass
    return common.clean_text(text, 200)


def http_fetch(config: Config, path: str, params: dict[str, str]) -> dict[str, Any]:
    """API 서버에 GET <주소><경로>?<파라미터> 를 보내고 응답 JSON 을 돌려준다."""
    query = f"?{urllib.parse.urlencode(params)}" if params else ""
    request = urllib.request.Request(f"{config.url.rstrip('/')}{path}{query}", headers=config.headers(), method="GET")
    try:
        with urllib.request.urlopen(request, timeout=config.timeout) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as error:  # URLError 의 하위 종류라서 먼저 잡는다
        with error:
            detail = error_text(error.read(500))
        raise QueryError("http", f"쿠버네티스가 오류로 답했습니다 (HTTP {error.code}) {detail}") from None
    except (urllib.error.URLError, http.client.HTTPException, OSError) as error:
        reason = getattr(error, "reason", error)
        raise QueryError("connection", f"쿠버네티스에 연결하지 못했습니다 ({type(reason).__name__})") from None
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


def check_names(namespace: str, pod: str | None) -> tuple[str, str | None]:
    """경로와 필터에 들어가는 값이라 쿠버네티스 이름 규칙에 맞는 것만 받는다."""
    namespace = namespace.strip() if isinstance(namespace, str) else ""
    if not namespace or len(namespace) > 63 or not NAMESPACE.match(namespace):
        raise ValueError("namespace 는 소문자, 숫자, '-' 로 된 쿠버네티스 이름이어야 합니다")
    if pod is not None:
        pod = pod.strip() if isinstance(pod, str) else ""
        if not pod or len(pod) > 253 or not POD_NAME.match(pod):
            raise ValueError("pod 는 소문자, 숫자, '-', '.' 로 된 쿠버네티스 이름이어야 합니다")
    return namespace, pod


def events_request(namespace: str, pod: str | None) -> tuple[str, dict[str, str]]:
    namespace, pod = check_names(namespace, pod)
    params = {"fieldSelector": f"involvedObject.kind=Pod,involvedObject.name={pod}"} if pod else {}
    return f"/api/v1/namespaces/{namespace}/events", params


def pods_request(namespace: str, pod: str | None) -> tuple[str, dict[str, str]]:
    namespace, pod = check_names(namespace, pod)
    params = {"fieldSelector": f"metadata.name={pod}"} if pod else {}
    return f"/api/v1/namespaces/{namespace}/pods", params


# ---- 응답 읽기 ----


def parse_items(response: dict[str, Any]) -> list[dict[str, Any]]:
    items = response.get("items")
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise QueryError("response", "응답에 items 목록이 없습니다")
    return items


def when(*values: Any) -> datetime | None:
    """앞에서부터 읽을 수 있는 첫 시각을 UTC 로 돌려준다. 읽을 수 없으면 None."""
    for value in values:
        if isinstance(value, str) and value:
            try:
                return common.parse_time(value)
            except ValueError:
                continue
    return None


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "unknown"


def digest(*parts: Any) -> str:
    return hashlib.sha1(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()[:6]


def event_record(item: dict[str, Any], namespace: str) -> tuple[s.Record, datetime] | None:
    """이벤트 하나를 Record 로. 시각을 읽을 수 없으면 None (시각을 지어낼 수 없다).

    id 는 이벤트 오브젝트(이름)와 처음 발생한 시각으로 만든다. 같은 이벤트가 또 일어나 count 가 늘어도 id 는 같다.
    """
    meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
    series = item.get("series") if isinstance(item.get("series"), dict) else {}
    first = when(item.get("firstTimestamp"), item.get("eventTime"), meta.get("creationTimestamp"))
    last = when(series.get("lastObservedTime"), item.get("lastTimestamp"), item.get("eventTime"), first and first.isoformat())
    if first is None or last is None:
        return None
    obj = item.get("involvedObject") if isinstance(item.get("involvedObject"), dict) else {}
    kind, name = str(obj.get("kind") or "unknown"), str(obj.get("name") or "unknown")
    reason, kind_of_event = str(item.get("reason") or "unknown"), str(item.get("type") or "unknown")
    count = item.get("count") or series.get("count") or 1
    message = common.clean_text(str(item.get("message") or ""), 500)
    source = item.get("reportingComponent") or (item.get("source") or {}).get("component")
    ident = meta.get("name") or meta.get("uid") or f"{kind}/{name}/{reason}"
    summary = f"{kind}/{name}: {reason} ({kind_of_event}) x{count}" + (f" - {common.clean_text(message, 200)}" if message else "")
    record = s.Record(
        id=common.make_record_id("k8s", slug(name), f"{slug(reason)}-{first.strftime('%H%M')}-{digest(namespace, ident)}"),
        source="kubernetes", at=last, summary=common.clean_text(summary, 300),
        raw={
            "namespace": namespace, "object_kind": kind, "object_name": name, "field_path": obj.get("fieldPath"),
            "reason": reason, "type": kind_of_event, "count": count, "message": message, "component": source,
            "first_seen": common.format_time(first), "last_seen": common.format_time(last),
        },
    )
    return record, last


def pod_record(item: dict[str, Any], namespace: str) -> s.Record:
    """파드 하나의 현재 상태를 Record 로. 같은 상태(재시작 횟수, 마지막 종료 시각)면 같은 id 가 나온다."""
    meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
    status = item.get("status") if isinstance(item.get("status"), dict) else {}
    name = str(meta.get("name") or "")
    if not name:
        raise QueryError("response", "파드 이름이 없는 항목이 있습니다")
    containers, notes, restarts, latest = [], [], 0, when(status.get("startTime"), meta.get("creationTimestamp"))
    for cs in status.get("containerStatuses") or []:
        if not isinstance(cs, dict):
            continue
        state = cs.get("state") if isinstance(cs.get("state"), dict) else {}
        current = next(iter(state), None)  # running, waiting, terminated 중 하나
        current_info = state.get(current) if isinstance(state.get(current), dict) else {}
        last = (cs.get("lastState") or {}).get("terminated") if isinstance(cs.get("lastState"), dict) else None
        last = last if isinstance(last, dict) else None
        finished = when(last.get("finishedAt")) if last else None
        count = int(cs.get("restartCount") or 0)
        restarts += count
        if finished and (latest is None or finished > latest):
            latest = finished
        containers.append({
            "name": cs.get("name"), "ready": cs.get("ready"), "restart_count": count, "state": current,
            "state_reason": current_info.get("reason"),
            "last_terminated": {"reason": last.get("reason"), "exit_code": last.get("exitCode"),
                                "finished_at": common.format_time(finished) if finished else None} if last else None,
        })
        if last:
            # 종료 시각을 같이 적는다. 재시작이 쌓인 파드는 이번 장애 때 죽은 건지 예전 기록인지 이것으로 가린다 (#58)
            end = f", {finished:%m-%d %H:%M:%S} UTC 종료" if finished else ""
            notes.append(f"{cs.get('name')} 마지막 종료 {last.get('reason') or 'unknown'}(exit {last.get('exitCode')}{end})")
        if current in ("waiting", "terminated") and current_info.get("reason"):
            notes.append(f"{cs.get('name')} 현재 {current} {current_info['reason']}")
    phase = status.get("phase") or "unknown"
    summary = f"{name}: {phase}, 재시작 {restarts}회" + ("; " + "; ".join(notes) if notes else "")
    stamp = latest or common.parse_time("1970-01-01T00:00:00Z")
    return s.Record(
        id=common.make_record_id("k8s", slug(name), f"status-{stamp.strftime('%H%M')}-{digest(namespace, meta.get('uid') or name, restarts, common.format_time(stamp))}"),
        source="kubernetes", at=stamp, summary=common.clean_text(summary, 400),
        raw={"namespace": namespace, "pod": name, "phase": phase, "reason": status.get("reason"),
             "restart_count": restarts, "containers": containers},
    )


# ---- 도구 본체 ----


def failed(error: QueryError) -> common.ToolOutput:
    return common.ToolOutput(
        status="error", error_kind=error.kind,
        summary=f"쿠버네티스를 조회하지 못했다 ({error.message}). 기록이 있는지 없는지 알 수 없다",
    )


def get_events(
    namespace: str, start: datetime, end: datetime, pod: str | None = None, *, fetch: Fetch | None = None
) -> common.ToolOutput:
    """네임스페이스의 이벤트 중 마지막 발생 시각이 start 이상 end 미만인 것을 오래된 순으로 돌려준다.

    pod 를 주면 그 파드에 대한 이벤트만. 가장 최근 100개까지만 돌려준다.
    Record 는 이벤트마다 하나다. raw 에 reason, type(Normal 또는 Warning), count, 처음과 마지막 발생 시각이 있다.
    결과가 없다는 것은 "문제가 없었다"가 아니다. 이벤트는 보통 1시간쯤 뒤 사라지고, 재시작 횟수와 OOMKilled
    같은 종료 이유는 이벤트가 아니라 get_pod_status 로 본다.
    잘못된 입력(이름 규칙 위반, 시간대 없음, 시작이 끝보다 늦음)은 ValueError, 서버 문제는 status="error" 다.
    """
    path, params = events_request(namespace, pod)
    start_utc, end_utc = common.to_utc(start), common.to_utc(end)
    if start_utc >= end_utc:
        raise ValueError("시작 시각이 끝 시각보다 앞이어야 합니다")
    namespace, pod = check_names(namespace, pod)
    period = f"UTC {common.format_time(start_utc)} ~ {common.format_time(end_utc)}"
    target = f"{namespace} 네임스페이스" + (f"의 파드 {pod}" if pod else "")
    try:
        items = parse_items(resolve_fetch(fetch)(path, params))
    except QueryError as error:
        return failed(error)

    parsed = [event_record(item, namespace) for item in items]
    skipped = sum(1 for x in parsed if x is None)
    inside = sorted((x for x in parsed if x and start_utc <= x[1] < end_utc), key=lambda x: x[1])
    if not inside:
        return common.ToolOutput(
            status="empty",
            summary=(f"{target} 이벤트 0건 ({period}). 조회는 됐지만 이 범위에 이벤트가 없다 (서버가 돌려준 이벤트 {len(items)}건 중). "
                     "정상이라는 뜻이 아니라 확인하지 못했다는 뜻이다. 이벤트는 보통 1시간쯤 뒤 사라지고, "
                     "재시작 횟수와 OOMKilled 같은 종료 이유는 이벤트가 아니라 파드 상태에 있다"),
        )
    records = [record for record, _ in inside[-MAX_EVENTS:]]
    warnings = sum(1 for r in records if r.raw["type"] == "Warning")
    summary = f"{target} 이벤트 {len(records)}건 ({period}; Warning {warnings})"
    if len(inside) > MAX_EVENTS:
        summary += f". 범위 안에 {len(inside)}건이 있어 최근 {MAX_EVENTS}건만 가져왔다"
    if skipped:
        summary += f". 시각을 읽지 못해 {skipped}건은 제외했다"
    return common.ToolOutput(status="ok", summary=summary, records=records)


def get_pod_status(namespace: str, pod: str | None = None, *, fetch: Fetch | None = None) -> common.ToolOutput:
    """파드의 현재 상태를 돌려준다: 재시작 횟수, 컨테이너별 현재 상태, 마지막 종료 이유(OOMKilled 등)와 종료 코드.

    pod 를 주지 않으면 네임스페이스의 파드를 모두(최대 100개) 본다. 파드마다 Record 하나, 시각(at)은 가장 최근 종료
    시각 또는 시작 시각이다. 이것은 지금 시점의 상태이고 과거 이력이 아니다. 과거는 이벤트와 지표를 함께 본다.
    CPU, 메모리 사용량은 여기에 없다 (Prometheus 에서 본다).
    """
    path, params = pods_request(namespace, pod)
    namespace, pod = check_names(namespace, pod)
    target = f"{namespace} 네임스페이스" + (f"의 파드 {pod}" if pod else "")
    try:
        items = parse_items(resolve_fetch(fetch)(path, params))
        records = [pod_record(item, namespace) for item in items[:MAX_PODS]]
    except QueryError as error:
        return failed(error)
    if not records:
        return common.ToolOutput(
            status="empty",
            summary=f"{target} 파드 0건. 조회는 됐지만 파드가 없다. 꺼져 있거나 이름이 틀렸을 수 있어 정상이라는 뜻이 아니라 확인하지 못했다는 뜻이다",
        )
    restarted = [r for r in records if r.raw["restart_count"]]
    summary = f"{target} 파드 {len(records)}개 (재시작한 파드 {len(restarted)}개)"
    if len(records) == 1 or restarted:
        summary += ". " + "; ".join(r.summary for r in (restarted or records)[:3])
    if len(items) > MAX_PODS:
        summary += f". 파드가 {len(items)}개라 {MAX_PODS}개만 가져왔다"
    return common.ToolOutput(status="ok", summary=summary, records=records)

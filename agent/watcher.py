"""에러 감시 프로그램. Prometheus 의 스팬 지표를 주기적으로 보고, 기준을 넘은 서비스가 있으면 에이전트를 부른다.

    30초마다 서비스별 에러율·p95 응답 시간 계산 → 2번 연속 기준 초과 → POST /investigate (60초 안에 함께 울린 서비스는 한 사건으로 묶음)

- 조회식은 대시보드(Headlamp 서비스 연결도)가 빨강·노랑을 정하는 것과 같다 (span_kind 가 SERVER, CONSUMER 인 스팬).
- 기준은 대시보드 빨강과 같은 에러율 5%, p95 1500ms. 노랑(2%, 500ms)은 거짓 경보를 막으려고 경보하지 않는다.
- 같은 서비스·규칙은 cooldown 동안 다시 보내지 않는다. 보내기에 실패하면 쿨다운을 걸지 않아 다음 주기에 다시 보낸다.
- 알림 모양은 팀 약속(docs/events.md) 그대로다. 칸을 더하지 않는다.
- 조회만 한다. Prometheus 나 에이전트 서버가 꺼져 있어도 죽지 않고 다음 주기를 기다린다.

실행: `python watcher.py` (환경 변수는 main() 참고)
"""

import json
import logging
import math
import os
import time
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import schemas as s
from tools import prometheus

log = logging.getLogger("watcher")

CALLS = "traces_span_metrics_calls_total"
SRV = 'span_kind=~"SPAN_KIND_SERVER|SPAN_KIND_CONSUMER"'
WINDOW = "2m"  # 지표가 1분마다 들어오므로 2분 이상이어야 한다 (대시보드와 같음)
QUERIES = {
    "rps": f"sum by (service_name) (rate({CALLS}{{{SRV}}}[{WINDOW}]))",
    "span_error_ratio": (
        f'sum by (service_name) (rate({CALLS}{{{SRV},status_code="STATUS_CODE_ERROR"}}[{WINDOW}]))'
        f" / sum by (service_name) (rate({CALLS}{{{SRV}}}[{WINDOW}]))"
    ),
    "span_p95_latency": (
        "histogram_quantile(0.95, sum by (service_name, le) "
        f"(rate(traces_span_metrics_duration_milliseconds_bucket{{{SRV}}}[{WINDOW}])))"
    ),
}

Post = Callable[[s.Alert], None]


def values(fetch: prometheus.Fetch, query: str) -> dict[str, float]:
    """조회식 결과를 {서비스: 값} 으로. NaN, Inf, 서비스 이름 없는 줄은 뺀다."""
    out = prometheus.query_instant(query, fetch=fetch)
    if out.status == "error":
        raise RuntimeError(out.summary)
    result = {}
    for record in out.records:
        name = record.raw.get("labels", {}).get("service_name")
        value = record.raw.get("value")
        if name and isinstance(value, (int, float)) and math.isfinite(value):
            result[name] = float(value)
    return result


class Watcher:
    def __init__(
        self,
        fetch: prometheus.Fetch,
        post: Post,
        *,
        err_limit: float = 0.05,
        p95_limit_ms: float = 1500,
        min_rps: float = 0.02,  # ser9 실측: payment·checkout 은 초당 0.08 정도라 0.1 이면 놓친다
        need: int = 2,
        cooldown: timedelta = timedelta(minutes=10),
        group_window: timedelta = timedelta(seconds=60),
    ):
        self.fetch, self.post = fetch, post
        self.limits = {"span_error_ratio": err_limit, "span_p95_latency": p95_limit_ms}
        self.min_rps, self.need, self.cooldown, self.group_window = min_rps, need, cooldown, group_window
        self.incident_at: datetime | None = None  # 마지막으로 보낸 사건의 시작 시각 (묶기 기준)
        self.streak: dict[tuple[str, str], int] = {}
        self.last_sent: dict[tuple[str, str], datetime] = {}

    def check(self, now: datetime) -> list[s.Alert]:
        """한 주기. 보낸 알림만 돌려준다. 조회나 보내기에 실패해도 예외를 내지 않는다."""
        try:
            rps = values(self.fetch, QUERIES["rps"])
            current = {rule: values(self.fetch, QUERIES[rule]) for rule in self.limits}
        except Exception as error:  # Prometheus 꺼짐, 설정 없음 등. 다음 주기에 다시 본다
            log.warning("Prometheus 조회 실패: %s", error)
            return []

        sent = []
        for rule, by_service in current.items():
            for service, value in sorted(by_service.items()):
                key = (service, rule)
                if rps.get(service, 0.0) < self.min_rps or value < self.limits[rule]:
                    self.streak.pop(key, None)
                    continue
                self.streak[key] = self.streak.get(key, 0) + 1
                last = self.last_sent.get(key)
                if self.streak[key] < self.need or (last and now - last < self.cooldown):
                    continue
                alert = s.Alert(source="prometheus", service=service, rule=rule, value=format_value(rule, value),
                                fired_at=now)
                # 묶기: 사건이 시작되고 group_window 안에 다른 서비스가 울리면 같은 사건으로 보고 보내지 않는다
                if self.incident_at and now - self.incident_at < self.group_window:
                    self.last_sent[key] = now
                    log.info("같은 사건으로 묶음: %s %s = %s", service, rule, alert.value)
                    continue
                try:
                    self.post(alert)
                except Exception as error:  # 쿨다운을 걸지 않아 다음 주기에 다시 보낸다
                    log.warning("에이전트 호출 실패 (%s %s): %s", service, rule, error)
                    continue
                self.last_sent[key] = now
                self.incident_at = now
                sent.append(alert)
                log.info("경보 보냄: %s %s = %s", service, rule, alert.value)
        # 지금 결과에 아예 없는 서비스는 연속이 끊긴 것으로 본다
        for key in [k for k in self.streak if k[0] not in current.get(k[1], {})]:
            self.streak.pop(key)
        return sent


def format_value(rule: str, value: float) -> str:
    return f"{value * 100:.1f}%" if rule == "span_error_ratio" else f"{value:.0f}ms"


def request_body(alert: s.Alert) -> dict:
    return {"alert": alert.model_dump(mode="json")}


def target_url() -> str:
    """에이전트 서버의 router(POST /investigate)로 바로 보낸다. 알람 프록시는 거치지 않는다 (#28)."""
    return f"{os.environ['AGENT_API_URL'].rstrip('/')}/investigate"


def http_post(url: str, timeout: float = 10) -> Post:
    def post(alert: s.Alert) -> None:
        request = urllib.request.Request(
            url,
            data=json.dumps(request_body(alert)).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:  # 4xx/5xx 는 HTTPError 로 올라온다
            log.info("조사 시작됨: %s", response.read(200).decode(errors="replace"))

    return post


def main() -> None:
    """환경 변수: PROMETHEUS_URL(필수, tools/prometheus.py 참고), AGENT_API_URL(필수, 예: https://agent-api.sunghoyaaa.com),
    WATCH_INTERVAL(초, 기본 30), WATCH_ERR_LIMIT(기본 0.05), WATCH_P95_MS(기본 1500)"""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    url = target_url()
    interval = float(os.getenv("WATCH_INTERVAL", "30"))
    watcher = Watcher(
        prometheus.resolve_fetch(None),
        http_post(url),
        err_limit=float(os.getenv("WATCH_ERR_LIMIT", "0.05")),
        p95_limit_ms=float(os.getenv("WATCH_P95_MS", "1500")),
    )
    log.info("감시 시작: %s초마다, 알림은 %s", interval, url)
    while True:
        watcher.check(datetime.now(UTC))
        time.sleep(interval)


if __name__ == "__main__":
    main()

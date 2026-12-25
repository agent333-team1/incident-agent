"""알람 프록시. 여러 곳에서 오는 경보를 받아 규칙으로 정리한 뒤 에이전트 서버의 POST /investigate 를 부른다.

    감시 프로그램 ─┐
    Grafana 경보  ─┼─ 알람 프록시 ─ POST {AGENT_API_URL}/investigate
    수동 버튼     ─┘

규칙 (판정 AI 없음)
- 같은 서비스·같은 규칙은 10분(cooldown)에 한 번만 보낸다 → duplicate
- 사건 하나가 시작되고 60초(group_window) 안에 다른 서비스가 울리면 같은 사건으로 묶고 보내지 않는다 → grouped.
  먼저 울린 서비스 하나로만 조사를 시작한다 (나중 것은 증상일 가능성이 크다).
- 보내기에 실패하면 기억하지 않는다 → 다음 경보 때 다시 보낸다.
- 보내는 알림은 팀 약속(docs/events.md) 다섯 칸 그대로다.

받는 곳
- POST /alerts          팀 약속 모양 {"alert": {...}} (감시 프로그램이 보냄)
- POST /alerts/grafana  Grafana 웹훅. labels 의 service_name(또는 service), alertname, startsAt, values 를 쓴다
- POST /alerts/manual   {"service": "..."} (대시보드의 수동 버튼)
- GET  /incidents       최근 사건 목록 (메모리에만 둠)

실행: `AGENT_API_URL=http://localhost:8000 uvicorn alert_proxy:from_env --factory --port 8010`
환경 변수: AGENT_API_URL, PROXY_COOLDOWN_MIN(기본 10), PROXY_GROUP_SEC(기본 60)
"""

import json
import logging
import os
import threading
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

import schemas as s

log = logging.getLogger("alert_proxy")
MAX_INCIDENTS = 100

Send = Callable[[s.Alert], dict[str, Any]]  # /investigate 응답(run_id 등)을 돌려준다
Status = Literal["sent", "duplicate", "grouped", "failed"]


@dataclass
class Incident:
    started: datetime
    alert: s.Alert  # 조사를 시작한 첫 경보
    run_id: str | None
    services: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Result:
    status: Status
    run_id: str | None = None
    reason: str = ""


class Proxy:
    def __init__(self, send: Send, *, cooldown: timedelta = timedelta(minutes=10),
                 group_window: timedelta = timedelta(seconds=60), clock: Callable[[], datetime] | None = None):
        self.send, self.cooldown, self.group_window = send, cooldown, group_window
        self.clock = clock or (lambda: datetime.now(UTC))
        self.last_sent: dict[tuple[str, str], datetime] = {}
        self.incidents: list[Incident] = []
        self.lock = threading.Lock()  # 경보가 동시에 와도 한 번만 보내게 한다

    def receive(self, alert: s.Alert) -> Result:
        with self.lock:
            now = self.clock()
            key = (alert.service, alert.rule)
            last = self.last_sent.get(key)
            if last and now - last < self.cooldown:
                return Result("duplicate", reason=f"{alert.service} {alert.rule} 은 {last.isoformat()} 에 이미 보냄")
            current = self.incidents[-1] if self.incidents else None
            if current and now - current.started < self.group_window:
                if alert.service not in current.services:
                    current.services.append(alert.service)
                self.last_sent[key] = now
                return Result("grouped", current.run_id, f"{current.alert.service} 사건에 묶음")
            try:
                response = self.send(alert)
            except Exception as error:  # 기억하지 않아 다음 경보 때 다시 보낸다
                log.warning("에이전트 호출 실패 (%s %s): %s", alert.service, alert.rule, error)
                return Result("failed", reason=str(error)[:200])
            run_id = response.get("run_id") if isinstance(response, dict) else None
            self.last_sent[key] = now
            self.incidents.append(Incident(now, alert, run_id, [alert.service]))
            del self.incidents[:-MAX_INCIDENTS]
            log.info("조사 시작 %s: %s %s = %s", run_id, alert.service, alert.rule, alert.value)
            return Result("sent", run_id)


# ---- 받는 모양 바꾸기 ----


def from_grafana(body: dict[str, Any]) -> list[s.Alert]:
    """Grafana 웹훅 본문에서 firing 경보만 팀 약속 모양으로 바꾼다. 서비스 이름 라벨이 없으면 건너뛴다."""
    alerts = []
    for item in body.get("alerts") or []:
        if not isinstance(item, dict) or item.get("status") != "firing":
            continue
        labels = item.get("labels") or {}
        service = labels.get("service_name") or labels.get("service")
        if not service:
            log.warning("서비스 라벨 없는 Grafana 경보를 건너뜀: %s", labels.get("alertname"))
            continue
        values = item.get("values") or {}
        value = next(iter(values.values()), "") if isinstance(values, dict) else ""
        try:
            fired_at = datetime.fromisoformat(item["startsAt"])
        except (KeyError, TypeError, ValueError):
            continue
        alerts.append(s.Alert(source="grafana", service=str(service), rule=str(labels.get("alertname") or "grafana"),
                              value=str(value), fired_at=fired_at))
    return alerts


def manual_alert(service: str, now: datetime) -> s.Alert:
    return s.Alert(source="manual", service=service, rule="manual", value="수동 조사 요청", fired_at=now)


# ---- HTTP ----


class AlertBody(BaseModel):
    alert: s.Alert


class ManualBody(BaseModel):
    service: str


def as_json(result: Result) -> dict[str, Any]:
    if result.status == "failed":
        raise HTTPException(502, f"에이전트 서버 호출 실패: {result.reason}")
    return {"status": result.status, "run_id": result.run_id, "reason": result.reason}


def create_app(proxy: Proxy) -> FastAPI:
    app = FastAPI(title="Alert Proxy")

    @app.post("/alerts")
    def receive(body: AlertBody) -> dict[str, Any]:
        return as_json(proxy.receive(body.alert))

    @app.post("/alerts/grafana")
    def grafana(body: dict[str, Any]) -> dict[str, Any]:
        results = [proxy.receive(a) for a in from_grafana(body)]
        return {"results": [{"status": r.status, "run_id": r.run_id, "reason": r.reason} for r in results]}

    @app.post("/alerts/manual")
    def manual(body: ManualBody) -> dict[str, Any]:
        return as_json(proxy.receive(manual_alert(body.service, proxy.clock())))

    @app.get("/incidents")
    def incidents() -> list[dict[str, Any]]:
        return [{"started": i.started.isoformat(), "run_id": i.run_id, "alert": i.alert.model_dump(mode="json"),
                 "services": i.services} for i in reversed(proxy.incidents)]

    return app


def http_send(api_url: str, timeout: float = 10) -> Send:
    def send(alert: s.Alert) -> dict[str, Any]:
        request = urllib.request.Request(
            f"{api_url.rstrip('/')}/investigate", data=json.dumps({"alert": alert.model_dump(mode="json")}).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read() or b"{}")

    return send


def from_env() -> FastAPI:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    proxy = Proxy(http_send(os.getenv("AGENT_API_URL", "http://localhost:8000")),
                  cooldown=timedelta(minutes=float(os.getenv("PROXY_COOLDOWN_MIN", "10"))),
                  group_window=timedelta(seconds=float(os.getenv("PROXY_GROUP_SEC", "60"))))
    return create_app(proxy)


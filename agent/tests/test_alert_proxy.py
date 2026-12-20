"""알람 프록시 테스트. 진짜 에이전트 서버 없이 보낸 알림을 목록에 모은다."""

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

import alert_proxy
import schemas as s

T0 = datetime(2026, 12, 20, 8, 0, tzinfo=UTC)


class Clock:
    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now


def alert(service="payment", rule="span_error_ratio", at=T0, value="7.0%"):
    return s.Alert(source="prometheus", service=service, rule=rule, value=value, fired_at=at)


def make(fail=False):
    sent, clock = [], Clock()

    def send(a):
        if fail:
            raise OSError("에이전트 서버 꺼짐")
        sent.append(a)
        return {"run_id": f"run-{len(sent):03d}"}

    return alert_proxy.Proxy(send, clock=clock), sent, clock


def test_first_alert_is_sent_right_away():
    proxy, sent, _ = make()
    result = proxy.receive(alert())
    assert result.status == "sent" and result.run_id == "run-001" and sent == [alert()]


def test_same_service_and_rule_within_10_minutes_is_duplicate():
    proxy, sent, clock = make()
    proxy.receive(alert())
    clock.now = T0 + timedelta(minutes=5)
    assert proxy.receive(alert(at=clock.now)).status == "duplicate"
    clock.now = T0 + timedelta(minutes=11)
    assert proxy.receive(alert(at=clock.now)).status == "sent"
    assert len(sent) == 2


def test_other_services_within_60_seconds_are_grouped_into_first():
    proxy, sent, clock = make()
    proxy.receive(alert("payment"))
    clock.now = T0 + timedelta(seconds=40)
    result = proxy.receive(alert("checkout", at=clock.now))
    assert result.status == "grouped" and result.run_id == "run-001"
    assert [a.service for a in sent] == ["payment"]
    assert proxy.incidents[-1].services == ["payment", "checkout"]


def test_after_group_window_a_new_service_starts_new_incident():
    proxy, sent, clock = make()
    proxy.receive(alert("payment"))
    clock.now = T0 + timedelta(seconds=90)
    assert proxy.receive(alert("checkout", at=clock.now)).status == "sent"
    assert [a.service for a in sent] == ["payment", "checkout"]


def test_failed_send_is_not_remembered():
    proxy, _, _ = make(fail=True)
    assert proxy.receive(alert()).status == "failed"
    proxy.send = lambda a: {"run_id": "run-009"}
    assert proxy.receive(alert()).status == "sent"


def test_grafana_webhook_becomes_team_alert():
    body = {"status": "firing", "alerts": [
        {"status": "firing", "labels": {"alertname": "PaymentErrors", "service_name": "payment"},
         "startsAt": "2026-12-20T17:00:00+09:00", "values": {"B": 0.123, "C": 1}},
        {"status": "resolved", "labels": {"alertname": "Old", "service_name": "cart"}, "startsAt": "2026-12-20T07:00:00Z"},
    ]}
    alerts = alert_proxy.from_grafana(body)
    assert alerts == [s.Alert(source="grafana", service="payment", rule="PaymentErrors", value="0.123", fired_at=T0)]


def test_grafana_alert_without_service_label_is_skipped():
    body = {"alerts": [{"status": "firing", "labels": {"alertname": "x"}, "startsAt": "2026-12-20T08:00:00Z"}]}
    assert alert_proxy.from_grafana(body) == []


def test_http_endpoints():
    proxy, sent, clock = make()
    client = TestClient(alert_proxy.create_app(proxy))
    r = client.post("/alerts", json={"alert": alert().model_dump(mode="json")})
    assert r.status_code == 200 and r.json()["status"] == "sent"
    r = client.post("/alerts/manual", json={"service": "checkout"})
    assert r.json()["status"] == "grouped"
    r = client.post("/alerts/grafana", json={"alerts": []})
    assert r.json() == {"results": []}
    assert client.post("/alerts", json={"alert": {"service": "x"}}).status_code == 422
    incidents = client.get("/incidents").json()
    assert incidents[0]["services"] == ["payment", "checkout"]


def test_manual_alert_shape():
    proxy, sent, clock = make()
    client = TestClient(alert_proxy.create_app(proxy))
    client.post("/alerts/manual", json={"service": "cart"})
    a = sent[0]
    assert (a.source, a.service, a.rule, a.value, a.fired_at) == ("manual", "cart", "manual", "수동 조사 요청", T0)


def test_failed_send_returns_502():
    proxy, _, _ = make(fail=True)
    client = TestClient(alert_proxy.create_app(proxy))
    assert client.post("/alerts", json={"alert": alert().model_dump(mode="json")}).status_code == 502

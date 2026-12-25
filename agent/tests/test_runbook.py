"""RunBook 최소판: 보관소의 사례 카드 저장·검색, 서비스 담당의 search_runbook 도구."""

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

AGENT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(AGENT.parent), str(AGENT)]

import archive  # noqa: E402
from agents import service  # noqa: E402
from agents.toolbox import Toolbox  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from tools import runbook  # noqa: E402

import schemas as s  # noqa: E402

AT = "2026-12-25T03:19:17Z"
SCOPE = s.Scope(start=datetime(2026, 12, 25, 3, 0, tzinfo=UTC), end=datetime(2026, 12, 25, 3, 20, tzinfo=UTC), targets=["checkout"])
SEED = {
    "_설명": "사례 카드",
    "payment-failure": {"symptom": "payment·checkout 에러율이 오른다", "cause": "payment 서비스가 결제 요청 일부를 거절한다",
                        "confusable": "checkout", "how_to_check": "payment 로그 Invalid token",
                        "resolution": "paymentFailure 플래그를 끈다"},
    "db-down": {"symptom": "frontend 에러율이 오른다", "cause": "astronomy-db 가 꺼져 product-catalog 가 DB 에 못 붙는다",
                "confusable": "product-catalog", "how_to_check": "product-catalog 로그 connection refused",
                "resolution": "astronomy-db 를 1개로 되돌린다"},
}


def store(tmp_path, seed=True):
    st = archive.Store(tmp_path / "a.db")
    if seed:
        path = tmp_path / "cards.json"
        path.write_text(json.dumps(SEED, ensure_ascii=False), encoding="utf-8")
        st.seed_runbook(path)
    return st


def test_seed_loads_cards_once_and_skips_notes(tmp_path):
    st = store(tmp_path)
    st.seed_runbook(tmp_path / "cards.json")  # 두 번 넣어도 늘지 않는다
    cards = st.search_runbook()
    assert sorted(c["id"] for c in cards) == ["seed-db-down", "seed-payment-failure"]
    assert all(c["source"] == "seed" for c in cards)


def test_search_ranks_by_service_and_keyword(tmp_path):
    st = store(tmp_path)
    assert st.search_runbook(service="payment")[0]["id"] == "seed-payment-failure"
    assert st.search_runbook(keyword="connection refused")[0]["id"] == "seed-db-down"
    assert st.search_runbook(service="kafka", keyword="lag") == []


def run_events(decision="approved"):
    alert = {"source": "watcher", "service": "checkout", "rule": "span_error_ratio", "value": "50.0%", "fired_at": AT}
    diag = {"cause": "payment 가 Invalid token 으로 결제를 거절", "target": "payment", "confidence": "high",
            "evidence_ids": ["log-payment-1"], "chain": [], "timeline": [], "ruled_out": [], "checks": []}
    return [
        {"type": "alert_received", "alert": alert},
        {"type": "tool_result", "records": [{"id": "log-payment-1", "summary": "payment: Payment request failed. Invalid token"}]},
        {"type": "analysis_done", "diagnosis": diag, "retries": []},
        {"type": "approval_requested", "round": 1, "plan": {"title": "paymentFailure 플래그 끄기"}},
        {"type": "approval_decided", "round": 1, "decision": decision, "reason": ""},
        {"type": "finished", "outcome": "recovered"},
    ]


def test_card_from_approved_run():
    card = archive.runbook_card("run-001", AT, run_events())
    assert card["id"] == f"run-{AT}/run-001" and card["source"] == "run-001"
    assert card["service"] == "payment"
    assert "Invalid token" in card["cause"] and "checkout" in card["symptom"]
    assert "Invalid token" in card["how_to_check"]
    assert card["resolution"] == "paymentFailure 플래그 끄기"


def test_no_card_without_approval_or_cause():
    assert archive.runbook_card("run-001", AT, run_events("rejected")) is None
    uncertain = [e for e in run_events() if e["type"] != "analysis_done"]
    assert archive.runbook_card("run-001", AT, uncertain) is None


def test_collector_saves_card_when_approved_run_finishes(tmp_path):
    st = store(tmp_path, seed=False)
    runs = {"run-001": {"run_id": "run-001", "finished": True, "events": run_events()}}

    def fetch(url):
        if url.endswith("/investigations"):
            return [{"run_id": "run-001", "started_at": AT, "status": "finished"}]
        return runs[url.rsplit("/", 1)[1]]

    archive.Collector(st, "http://agent", None, tmp_path, fetch=fetch).tick()
    assert [c["source"] for c in st.search_runbook(service="payment")] == ["run-001"]


def test_api_search(tmp_path):
    client = TestClient(archive.create_app(store(tmp_path), None))
    body = client.get("/reports/api/runbook", params={"service": "payment", "q": "Invalid token"}).json()
    assert body["cards"][0]["id"] == "seed-payment-failure"
    assert len(client.get("/reports/api/runbook").json()["cards"]) == 2


def test_tool_turns_cards_into_records():
    card = {"id": "seed-payment-failure", "service": "", "created_at": AT, **SEED["payment-failure"], "source": "seed"}
    out = runbook.search_runbook("payment", "Invalid token", fetch=lambda params: {"cards": [card]})
    assert out.status == "ok" and out.records[0].id == "runbook-seed-payment-failure"
    assert out.records[0].source == "runbook" and "근거 아님" in out.summary
    assert runbook.search_runbook("kafka", None, fetch=lambda params: {"cards": []}).status == "empty"


def test_tool_without_url_is_config_error(monkeypatch):
    monkeypatch.delenv("RUNBOOK_URL", raising=False)
    out = runbook.search_runbook("payment", None)
    assert out.status == "error" and out.error_kind == "config"


def test_service_offers_runbook_only_when_url_set(monkeypatch):
    monkeypatch.delenv("RUNBOOK_URL", raising=False)
    assert "search_runbook" not in service.allowed_tools()
    monkeypatch.setenv("RUNBOOK_URL", "http://archive/reports/api/runbook")
    assert "search_runbook" in service.allowed_tools()
    assert "search_runbook" not in Toolbox().tools  # 다른 담당(의존성)은 받지 않는다
    box = Toolbox(fetchers={"runbook": lambda params: {"cards": []}}, extra=("search_runbook",))
    assert box.execute("search_runbook", {"service": "payment"}, SCOPE).status == "empty"


def test_runbook_used_judgment():
    call = {"type": "tool_call", "call_id": "c1", "tool": "search_runbook"}
    hit = {"type": "tool_result", "call_id": "c1", "records": [{"id": "runbook-seed-payment-failure"}]}
    assert archive.runbook_used([])["verdict"] == "n/a"
    assert archive.runbook_used([call, {**hit, "records": []}])["verdict"] == "fail"
    judged = archive.runbook_used([call, hit])
    assert judged["verdict"] == "pass" and "seed-payment-failure" in judged["detail"]


def test_api_card_by_id(tmp_path):
    client = TestClient(archive.create_app(store(tmp_path), None))
    assert client.get("/reports/api/runbook/seed-db-down").json()["source"] == "seed"
    assert client.get("/reports/api/runbook/run-2026-12-25T03:19:17Z/run-001").status_code == 404

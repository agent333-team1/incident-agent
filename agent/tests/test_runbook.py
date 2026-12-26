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


def run_events(decision="approved", value="50.0%", cause='payment 가 "Invalid token" 으로 결제를 거절 (03:18 부터 13건)'):
    alert = {"source": "watcher", "service": "checkout", "rule": "span_error_ratio", "value": value, "fired_at": AT}
    diag = {"cause": cause, "target": "payment", "confidence": "high",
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
    assert card["sig"] == "payment|span_error_ratio|invalid token" and card["source"] == "run-001"
    assert card["service"] == "payment" and "50.0%" not in card["symptom"]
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
    assert st.card_of_run(f"{AT}/run-001")["service"] == "payment"


def test_same_kind_adds_hit_not_card(tmp_path):
    st = store(tmp_path, seed=False)
    first, new1 = st.record_run(f"{AT}/run-001", archive.runbook_card("run-001", AT, run_events()))
    later = "2026-12-25T04:04:52Z"
    other = archive.runbook_card("run-007", later, run_events(value="33.3%", cause='payment가 gold 결제를 "Invalid token!" 으로 거절 (04:03~04:05, 7건)'))
    second, new2 = st.record_run(f"{later}/run-007", other)
    again, new3 = st.record_run(f"{later}/run-007", other)  # 같은 조사는 두 번 세지 않는다
    assert (new1, new2, new3) == (True, False, False) and first == second == again
    [card] = st.search_runbook()
    assert card["hits"] == 2 and card["last_seen"] == later and card["source"] == "run-001"
    db = archive.runbook_card("run-002", later, run_events(cause="astronomy-db 가 꺼짐", value="80%"))
    db["service"], db["sig"] = "astronomy-db", "astronomy-db|span_error_ratio|"
    assert st.record_run(f"{later}/run-002", db)[1] is True
    assert len(st.search_runbook()) == 2


def test_search_uses_normalized_text(tmp_path):
    st = store(tmp_path, seed=False)
    st.record_run(f"{AT}/run-001", archive.runbook_card("run-001", AT, run_events()))
    assert st.search_runbook(keyword="INVALID-TOKEN")[0]["service"] == "payment"
    assert st.search_runbook(keyword="50.0% 13") == []  # 숫자만으로는 맞지 않는다


def test_norm_and_signature():
    assert archive.norm("Invalid token! at 2026-12-25T03:19:17Z 33.3% id 9f8e7d6c5b4a") == "invalid token at id"
    assert archive.signature_of('payment가 "Invalid token"으로 거절') == "invalid token"
    assert archive.signature_of("원인 문구 없음") == ""
    # 실제 ser9 두 조사: 따옴표 문구 길이가 달라도 같은 키
    assert archive.signature_of('"Payment request failed. Invalid token"(gold)으로 거절') == "invalid token"
    assert archive.signature_of('payment가 "custom failure 42" 로 거절') == "custom failure"
    proof = ["product-catalog: failed to query: dial tcp 10.0.0.5:5432: connect: Connection refused"]
    assert archive.signature_of("astronomy-db 가 꺼져 product-catalog 가 DB 에 못 붙음", proof) == "connection refused"


def test_same_service_rule_all_returned(tmp_path):
    """원인이 다른 DB 장애 카드들도 같은 서비스면 전부 나온다 (AI 가 실제 로그와 대조해 고른다)."""
    st = store(tmp_path, seed=False)
    for i, (sig, at) in enumerate([("connection refused", AT), ("too many connections", "2026-12-25T04:00:00Z"), ("disk full", "2026-12-25T04:10:00Z")]):
        st.add_card({"id": f"rb-db-{i}", "sig": f"astronomy-db|span_error_ratio|{sig}", "service": "astronomy-db",
                     "rule": "span_error_ratio", "signature": sig, "cause": sig, "source": f"run-00{i}", "created_at": at})
    assert len(st.search_runbook(service="astronomy-db")) == 3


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
    assert client.get(f"/reports/api/runbook/run/{AT}/run-001").status_code == 404


def test_prompt_mentions_runbook_lookup():
    text = (AGENT / "prompts" / "service.md").read_text(encoding="utf-8")
    assert "search_runbook" in text and "근거가 아니다" in text


def test_write_api_off_without_admin_key(tmp_path, monkeypatch):
    monkeypatch.delenv("RUNBOOK_ADMIN_KEY", raising=False)
    client = TestClient(archive.create_app(store(tmp_path), None))
    assert client.delete("/reports/api/runbook/seed-db-down", headers={"X-Admin-Key": "x"}).status_code == 403
    assert client.get("/reports/api/runbook/seed-db-down").status_code == 200


def test_write_api_with_admin_key(tmp_path, monkeypatch):
    monkeypatch.setenv("RUNBOOK_ADMIN_KEY", "test-key")
    st = store(tmp_path, seed=False)
    st.record_run(f"{AT}/run-001", archive.runbook_card("run-001", AT, run_events()))
    [card] = st.search_runbook()
    client = TestClient(archive.create_app(st, None))
    ok, bad = {"X-Admin-Key": "test-key"}, {"X-Admin-Key": "nope"}
    path = f"/reports/api/runbook/{card['id']}"
    assert client.patch(path, json={"resolution": "x"}, headers=bad).status_code == 401
    assert client.patch(path, json={"hits": 9}, headers=ok).status_code == 422  # 횟수·키는 못 고친다
    body = client.patch(path, json={"resolution": "paymentFailure 플래그 끄기"}, headers=ok).json()
    assert body["resolution"] == "paymentFailure 플래그 끄기" and body["hits"] == 1
    new = {"service": "astronomy-db", "rule": "span_error_ratio", "cause": 'DB 가 꺼져 "connection refused"', "resolution": "DB 되살리기"}
    made = client.post("/reports/api/runbook", json=new, headers=ok)
    assert made.status_code == 201 and made.json()["signature"] == "connection refused" and made.json()["source"] == "manual"
    assert client.post("/reports/api/runbook", json=new, headers=ok).status_code == 409
    assert client.delete(path, headers=ok).json() == {"deleted": card["id"]}
    assert st.card_of_run(f"{AT}/run-001") is None and client.delete(path, headers=ok).status_code == 404


def test_api_limit_up_to_100_but_tool_keeps_5(tmp_path):
    st = store(tmp_path, seed=False)
    for i in range(8):
        st.add_card({"id": f"rb-payment-{i}", "sig": f"payment|r|s{i}", "service": "payment", "cause": f"c{i}",
                     "source": "manual", "created_at": AT})
    client = TestClient(archive.create_app(st, None))
    assert len(client.get("/reports/api/runbook", params={"service": "payment", "limit": 100}).json()["cards"]) == 8
    sent = {}
    runbook.search_runbook("payment", None, 50, fetch=lambda p: sent.update(p) or {"cards": []})
    assert sent["limit"] == "5"

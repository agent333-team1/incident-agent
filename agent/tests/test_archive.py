"""조사 기록 보관소 (#31)."""

import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT)]

import archive  # noqa: E402

ANSWERS = ROOT / "eval" / "answers"


def run_events(target: str = "payment") -> list[dict]:
    return [
        {"seq": 1, "run_id": "run-001", "at": "2026-12-22T05:00:10Z", "type": "alert_received",
         "alert": {"source": "manual", "service": "checkout", "rule": "manual", "value": "x", "fired_at": "2026-12-22T05:00:10Z"}},
        {"seq": 2, "run_id": "run-001", "at": "2026-12-22T05:00:20Z", "type": "tool_result", "agent": "service", "call_id": "c1",
         "summary": "s", "records": [{"id": "r1", "source": "jaeger", "at": "2026-12-22T05:00:00Z", "summary": "Invalid token"}]},
        {"seq": 3, "run_id": "run-001", "at": "2026-12-22T05:01:00Z", "type": "analysis_done", "retries": [],
         "diagnosis": {"cause": "결제 거절", "target": target, "confidence": "high", "evidence_ids": ["r1"], "chain": [],
                       "timeline": [], "ruled_out": [], "checks": []}},
    ]


class Fake:
    def __init__(self) -> None:
        self.status, self.events = "running", run_events()[:1]
        self.faults = [{"id": "payment-failure", "name": "결제 실패", "active": True, "on_at": "2026-12-22T05:00:00+00:00"}]

    def __call__(self, url: str):
        if url.endswith("/faults"):
            return self.faults
        if url.endswith("/investigations"):
            return [{"run_id": "run-001", "started_at": "2026-12-22T05:00:10Z", "status": self.status, "outcome": None,
                     "alert": run_events()[0]["alert"]}]
        return {"run_id": "run-001", "finished": self.status == "finished", "events": self.events}


def setup(tmp_path):
    store = archive.Store(tmp_path / "a.db")
    fake = Fake()
    return store, fake, archive.Collector(store, "http://agent", "http://faults", ANSWERS, fetch=fake)


def test_saves_run_with_fault_name_and_updates_when_it_grows(tmp_path):
    store, fake, c = setup(tmp_path)
    assert c.tick() == 1
    assert c.tick() == 0  # 바뀐 게 없으면 다시 받지 않는다
    fake.events, fake.status = run_events(), "finished"
    assert c.tick() == 1
    row = store.list()[0]
    assert (row["fault"], row["target"], row["status"], row["event_count"]) == ("payment-failure", "payment", "finished", 3)
    fake.events = []
    assert c.tick() == 0  # 끝난 조사는 다시 받지 않는다


def test_grades_with_answer_sheet(tmp_path):
    store, fake, c = setup(tmp_path)
    fake.events, fake.status = run_events(), "finished"
    c.tick()
    g = store.list()[0]["grade"]
    assert g["root_cause"]["verdict"] == "pass"
    assert g["evidence"]["verdict"] == "pass"


def test_wrong_target_fails_and_unknown_fault_is_not_graded(tmp_path):
    store, fake, c = setup(tmp_path)
    fake.events, fake.status = run_events("checkout"), "finished"
    c.tick()
    assert store.list()[0]["grade"]["root_cause"]["verdict"] == "fail"
    store2, fake2, c2 = setup(tmp_path / "b")
    fake2.faults = []
    c2.tick()
    assert store2.list()[0]["fault"] is None and store2.list()[0]["grade"] is None


def test_restarted_server_reusing_run_id_is_a_new_run(tmp_path):
    store, fake, c = setup(tmp_path)
    c.tick()
    fake_inv = fake.__call__
    fake.__call__ = None
    c.fetch = lambda url: ([{"run_id": "run-001", "started_at": "2026-12-22T09:00:00Z", "status": "running", "outcome": None}]
                           if url.endswith("/investigations") else fake_inv(url))
    c.tick()
    assert len(store.list()) == 2


def test_api_and_page(tmp_path):
    store, fake, c = setup(tmp_path)
    fake.events, fake.status = run_events(), "finished"
    c.tick()
    client = TestClient(archive.create_app(store, None))
    rows = client.get("/reports/api/runs").json()
    one = client.get(f"/reports/api/runs/{rows[0]['key']}").json()
    assert len(one["events"]) == 3
    assert client.get("/reports/api/runs/none/run-9").status_code == 404
    assert "조사 기록 보관소" in client.get("/reports").text

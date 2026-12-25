"""GET /runs/{run_id}: 대시보드가 지금 단계를 한 번에 읽는 길 (SSE 없이)."""
from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi.testclient import TestClient

import main
import schemas as s

AT = datetime(2026, 12, 20, 8, 48, 20, tzinfo=timezone.utc)


def put(run_id, events, finished):
    for i, e in enumerate(events, 1):
        e.seq, e.run_id = i, run_id
    main.investigations[run_id] = SimpleNamespace(events=events, finished=finished)


def test_runs_returns_events_so_far():
    put("run-901", [s.AgentStarted(at=AT, agent="service")], False)
    try:
        body = TestClient(main.app).get("/runs/run-901").json()
    finally:
        main.investigations.pop("run-901")
    assert body["run_id"] == "run-901"
    assert body["finished"] is False
    assert [e["type"] for e in body["events"]] == ["agent_started"]
    assert body["events"][0]["agent"] == "service"


def test_runs_unknown_is_404():
    assert TestClient(main.app).get("/runs/run-999").status_code == 404

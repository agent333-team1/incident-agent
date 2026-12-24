import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "eval"))
import finalize  # noqa: E402

LOG = """2026-12-20 13:01:00,000 WARNING 에이전트 호출 실패 (checkout span_p95_latency): HTTP Error 502
2026-12-20 13:05:14,100 WARNING 에이전트 호출 실패 (payment span_error_ratio): HTTP Error 502
2026-12-20 13:05:14,200 WARNING 에이전트 호출 실패 (checkout span_error_ratio): HTTP Error 502
2026-12-20 14:30:00,000 WARNING 에이전트 호출 실패 (cart span_error_ratio): HTTP Error 502
Collecting pydantic
"""


def _run(tmp: Path, scenario: str, on: str, off: str, culprit: str) -> Path:
    d = tmp / scenario / on.replace("-", "").replace(":", "")
    d.mkdir(parents=True)
    (d / "answer.json").write_text(json.dumps({"scenario": scenario, "culprit": culprit, "fault_on_at": on, "fault_off_at": off}), encoding="utf-8")
    return d


def test_split_alerts_cards_index(tmp_path, monkeypatch):
    monkeypatch.setattr(finalize, "BACKDATA", tmp_path)
    first = _run(tmp_path, "payment-failure", "2026-12-20T13:02:46Z", "2026-12-20T13:12:49Z", "payment")
    second = _run(tmp_path, "payment-failure", "2026-12-20T16:18:00Z", "2026-12-20T16:28:00Z", "payment")
    twin = _run(tmp_path, "payment-down", "2026-12-20T14:31:03Z", "2026-12-20T14:41:03Z", "payment")
    cards = {"payment-failure": {"cause": "x"}, "payment-down": {"cause": "y"}}

    index = finalize.finalize(LOG, cards)

    a1 = json.loads((first / "answer.json").read_text(encoding="utf-8"))
    assert a1["split"] == "train" and a1["case_card"] == {"cause": "x"}
    assert a1["watcher_fired"] and a1["watcher"]["caught_culprit"]
    assert a1["watcher"]["first_alert_after_s"] == 148
    assert a1["watcher"]["fired_while_on"] == ["checkout span_error_ratio", "payment span_error_ratio"]
    alerts = json.loads((first / "alert.json").read_text(encoding="utf-8"))["alerts"]
    assert len(alerts) == 3  # 13:01 은 켜기 전 2분 안이라 기록에는 남고, 켜진 동안 경보로는 세지 않는다

    a2 = json.loads((second / "answer.json").read_text(encoding="utf-8"))
    assert a2["split"] == "test" and "case_card" not in a2 and a2["recording"] == 2
    assert not a2["watcher_fired"]

    a3 = json.loads((twin / "answer.json").read_text(encoding="utf-8"))
    assert a3["split"] == "test" and "case_card" not in a3
    assert a3["watcher"]["first_alert_after_s"] is None

    assert [r["split"] for r in index] == ["test", "train", "test"]
    assert json.loads((tmp_path / "index.json").read_text(encoding="utf-8")) == index

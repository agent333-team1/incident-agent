"""eval/replay_run.py: 녹화로 조사를 돌리고 바로 채점하는 흐름. AI 키 없이 가짜 담당으로 확인한다."""

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "agent")]

from agents import dependency, infra, service  # noqa: E402
from eval import replay_run, runs  # noqa: E402
from tools import replay  # noqa: E402


def bundle(scenario="db-down", split="train"):
    return replay_run.bundles(split, scenario)[0]


def test_bundles_filters_split_and_scenario():
    assert {b["split"] for b in replay_run.bundles("test", None)} == {"test"}
    assert all(b["scenario"] == "db-down" for b in replay_run.bundles("all", "db-down"))
    assert not replay_run.bundles("all", "normal")  # 채점기용 정답이 없는 장애 아님 묶음은 뺀다
    assert len(replay_run.bundles("all", None)) == len(replay_run.bundles("test", None)) + len(replay_run.bundles("train", None))


def test_replaying_swaps_tools_and_restores():
    b = bundle()
    folder = replay_run.BACKDATA / b["path"]
    _, scope = replay.start(folder)
    before = (service.Toolbox, dependency.Toolbox, infra.InfraTools)
    with replay_run.replaying(folder, scope):
        box = service.Toolbox(defaults={"namespace": "otel-demo"})
        assert set(box.fetchers) == {"opensearch", "prometheus", "jaeger", "kubernetes"}
        tools = infra.InfraTools("otel-demo")
        assert tools.clock() == scope.end
    assert (service.Toolbox, dependency.Toolbox, infra.InfraTools) == before


def test_run_saves_and_scores(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    snap = asyncio.run(replay_run.run_once(bundle()))
    assert snap["finished"] and snap["events"]
    runs.save(snap, "db-down", tmp_path)
    text = replay_run.score(tmp_path)
    assert "담당 AI 점수" in text and "db-down" in text


def test_main_refuses_without_key(monkeypatch, capsys):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert asyncio.run(replay_run.main(["--scenario", "db-down"])) == 2
    assert "OPENAI_API_KEY" in capsys.readouterr().out


def test_start_skips_false_alarm_before_fault():
    """db-down 2회차(test)는 장애 켜기 전 16:59:53 에 checkout 거짓 경보가 먼저 있다."""
    b = bundle("db-down", "test")
    alert, scope = replay_run.start(replay_run.BACKDATA / b["path"], b["fault_on_at"])
    assert alert.fired_at >= replay.to_dt(b["fault_on_at"])
    assert scope.start <= alert.fired_at <= scope.end
    earliest, _ = replay.start(replay_run.BACKDATA / b["path"])
    assert earliest.fired_at < alert.fired_at

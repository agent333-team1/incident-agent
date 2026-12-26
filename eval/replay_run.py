"""녹화 재생 평가: 녹화 묶음(eval/backdata)으로 조사를 돌리고 바로 채점해 점수표를 찍는다.

실행 (저장소 루트에서, OPENAI_API_KEY 가 있어야 진짜 AI 가 돈다):
  python eval/replay_run.py                      # test 묶음 전부
  python eval/replay_run.py --split train        # train 묶음만 (all 은 전부)
  python eval/replay_run.py --scenario db-down   # 한 장애만
  python eval/replay_run.py --times 3            # 묶음마다 3번씩

- 조회 도구는 agent/tools/replay.py 가 녹화로 답한다. 장비에 장애를 내지 않고 에이전트 코드도 바꾸지 않는다.
- 승인 요청에는 자동으로 승인한다. 복구 실행은 아직 가짜라 실제 장비는 건드리지 않는다.
- 결과는 eval/runs/replay-<시각>/<시나리오>/*.json 에 저장하고, 끝나면 eval/grade.py 와 같은 점수표를 찍고 score.txt 로도 남긴다.
- 장애 아님(normal) 묶음은 채점기용 정답이 없어 빼고, 감시 경보가 없는 묶음은 조사를 시작할 수 없어 건너뛴다.
"""

import argparse
import asyncio
import contextlib
import io
import json
import os
import sys
import time
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "agent")]

import graph  # noqa: E402
import schemas as s  # noqa: E402
from agents import dependency, infra, service  # noqa: E402
from agents.infra_tools import InfraTools  # noqa: E402
from agents.toolbox import Toolbox  # noqa: E402
from eval import answers, grade, runs  # noqa: E402
from tools import replay  # noqa: E402

BACKDATA = ROOT / "eval" / "backdata"


def bundles(split: str, scenario: str | None) -> list[dict]:
    index = json.loads((BACKDATA / "index.json").read_text(encoding="utf-8"))
    return [b for b in index
            if (split == "all" or b["split"] == split) and (scenario is None or b["scenario"] == scenario)
            and not answers.read(answers.ANSWERS_DIR / f"{b['scenario']}.json").get("expect_no_alert")]


@contextlib.contextmanager
def replaying(folder: Path, scope: s.Scope):
    """담당 AI 들이 만드는 조회 도구를 녹화 재생으로 바꿔 끼운다. 끝나면 되돌린다."""
    f = replay.fetchers(folder)
    saved = (service.Toolbox, dependency.Toolbox, infra.InfraTools)
    service.Toolbox = dependency.Toolbox = partial(Toolbox, fetchers=f)
    # 인프라 도구는 '지금' 을 기준으로 범위를 잡으므로 녹화 시각으로 맞춘다
    infra.InfraTools = partial(InfraTools, fetchers={k: f[k] for k in ("prometheus", "kubernetes")},
                               clock=lambda: scope.end)
    try:
        yield
    finally:
        service.Toolbox, dependency.Toolbox, infra.InfraTools = saved


async def approve(round: int) -> s.ApprovalRequest:
    return s.ApprovalRequest(round=round, decision="approved", reason="재생 평가: 자동 승인")


def start(folder: Path, fault_on_at: str | None) -> tuple[s.Alert, s.Scope]:
    """장애를 켠 뒤 첫 감시 경보로 조사를 시작한다.

    녹화 17묶음 중 10묶음은 장애를 켜기 1~2분 전에 checkout p95 거짓 경보가 먼저 나 있어서,
    replay.start 처럼 가장 이른 경보를 쓰면 장애와 상관없는 경보를 조사하게 된다.
    켠 시각은 index.json 에 있고 정답(answer.json)이 아니다. 켠 뒤 경보가 없으면 replay.start 와 같게 한다.
    """
    if fault_on_at:
        bundle = replay.Bundle(folder)
        on = replay.to_dt(fault_on_at)
        after = [a for a in bundle.alerts if replay.to_dt(a["at"]) >= on]
        if after:
            first = min(after, key=lambda a: a["at"])
            fired = replay.to_dt(first["at"])
            alert = s.Alert(source="replay", service=first["service"], rule=first["rule"], value=replay.NOTE,
                            fired_at=fired)
            return alert, s.Scope(start=fired - replay.LOOKBACK, end=fired + replay.AFTER, targets=[first["service"]])
    return replay.start(folder)


async def run_once(bundle: dict) -> dict:
    folder = BACKDATA / bundle["path"]
    alert, scope = start(folder, bundle.get("fault_on_at"))
    with replaying(folder, scope):
        events = [e async for e in graph.run(s.StartRequest(alert=alert), approve)]
    return {"run_id": f"replay-{bundle['scenario']}-{bundle['recording']}-{int(time.time() * 1000)}",
            "bundle": bundle["path"], "split": bundle["split"],
            "finished": any(isinstance(e, s.Finished) for e in events),
            "events": [e.model_dump(mode="json") for e in events]}


def score(folder: Path) -> str:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        grade.main_for(folder)
    return out.getvalue()


async def main(argv: list[str]) -> int:
    os.environ.pop("RUNBOOK_URL", None)  # 재생 평가에서는 RunBook 을 끈다 (카드에 정답이 있다)
    p = argparse.ArgumentParser(description="녹화 재생으로 조사를 돌리고 바로 채점한다")
    p.add_argument("--split", choices=["test", "train", "all"], default="test")
    p.add_argument("--scenario")
    p.add_argument("--times", type=int, default=1)
    p.add_argument("--out", type=Path)
    a = p.parse_args(argv)

    if not service.enabled():
        print("OPENAI_API_KEY 가 없어 담당 AI 가 가짜로 돕니다. 점수가 의미 없으니 키를 넣고 다시 돌리세요.")
        return 2
    todo = bundles(a.split, a.scenario)
    if not todo:
        print("조건에 맞는 녹화 묶음이 없습니다")
        return 1
    out = a.out or runs.RUNS_DIR / f"replay-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"
    for b in todo:
        for n in range(a.times):
            label = f"{b['split']} {b['scenario']} #{b['recording']} ({n + 1}/{a.times})"
            try:
                snap = await run_once(b)
            except ValueError as error:  # 감시 경보가 없는 묶음
                print(f"건너뜀 {label}: {error}")
                break
            except Exception as error:  # 한 묶음이 실패해도 나머지는 돌린다
                print(f"실패 {label}: {type(error).__name__}: {error}")
                continue
            path = runs.save(snap, b["scenario"], out)
            print(f"완료 {label}: 이벤트 {len(snap['events'])}개, {'끝남' if snap['finished'] else '안 끝남'} -> {path.name}")
    text = score(out)
    (out / "score.txt").write_text(text, encoding="utf-8")
    print("\n" + text)
    print(f"점수표: {out / 'score.txt'}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))

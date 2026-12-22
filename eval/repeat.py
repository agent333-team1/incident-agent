"""반복 실험: 장애 켜기 → 감시 프로그램이 알아채 조사 시작 → 장애 끄기 → 조사 결과 저장, 을 N번.

실행 (저장소 루트에서):
  FLAG_CMD='bash setflag.sh {name} {variant}' ALERT_PROXY_URL=... AGENT_API_URL=... \
    python eval/repeat.py payment-failure 5
  - FLAG_CMD: 플래그를 바꾸는 명령. {name} {variant} 자리에 정답지의 flag 값이 들어간다 (서버마다 달라 환경 변수로 받는다)
  - 프록시와 감시 프로그램의 쿨다운(기본 10분) 때문에 같은 장애는 10분에 한 번만 조사된다. 그래서 회차 사이에 GAP_MIN(기본 11)분 쉰다.
  - 조사는 지휘관이 승인을 기다리는 곳(승인 요청)이나 끝(finished)이나 원인 불확실에서 멈춘 것으로 보고 저장한다.
공유 서버의 장애 플래그를 켜는 스크립트라 돌리기 전에 서버 주인에게 확인받는다.
"""

import json
import os
import shlex
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "agent")]

from eval import answers, runs  # noqa: E402

STOP_TYPES = {"approval_requested", "finished", "cause_uncertain"}


def get_json(url: str):
    with urllib.request.urlopen(url, timeout=10) as r:
        return json.load(r)


def set_flag(cmd: str, name: str, variant: str) -> None:
    subprocess.run(shlex.split(cmd.format(name=name, variant=variant)), check=True)


def wait_new_run(proxy_url: str, since: datetime, timeout_s: int) -> str | None:
    end = time.time() + timeout_s
    while time.time() < end:
        for inc in get_json(f"{proxy_url.rstrip('/')}/incidents"):
            if inc["run_id"] and datetime.fromisoformat(inc["started"]) >= since:
                return inc["run_id"]
        time.sleep(15)
    return None


def wait_stopped(api_url: str, run_id: str, timeout_s: int) -> dict:
    end, snap = time.time() + timeout_s, {}
    while time.time() < end:
        snap = runs.fetch(api_url, run_id)
        if snap["finished"] or any(e["type"] in STOP_TYPES for e in snap["events"]):
            return snap
        time.sleep(15)
    return snap  # 시간 초과여도 지금까지를 저장한다 (채점에서 원인 없음으로 걸린다)


def main() -> None:
    scenario, times = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 5
    _, data = answers.load(scenario)
    flag, cmd = data["flag"], os.environ["FLAG_CMD"]
    proxy_url, api_url = os.environ["ALERT_PROXY_URL"], os.environ["AGENT_API_URL"]
    gap = float(os.getenv("GAP_MIN", "11")) * 60
    for i in range(1, times + 1):
        since = datetime.now(timezone.utc)
        print(f"[{i}/{times}] {flag['name']} = {flag['on']}", flush=True)
        set_flag(cmd, flag["name"], flag["on"])
        try:
            run_id = wait_new_run(proxy_url, since, timeout_s=10 * 60)
        finally:
            set_flag(cmd, flag["name"], flag["off"])  # 무슨 일이 있어도 장애는 끈다
        if not run_id:
            print(f"[{i}/{times}] 10분 안에 조사가 시작되지 않음. 건너뜀", flush=True)
        else:
            path = runs.save(wait_stopped(api_url, run_id, timeout_s=15 * 60), scenario)
            print(f"[{i}/{times}] {run_id} 저장: {path}", flush=True)
        if i < times:
            time.sleep(gap)


if __name__ == "__main__":
    main()

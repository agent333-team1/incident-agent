"""백데이터 묶음을 학습 평가에 쓸 모양으로 마무리한다.

capture.py 가 만든 eval/backdata/<시나리오>/<켠 시각>/ 묶음마다:
- alert.json: 감시 프로그램 로그에서 그 묶음 시간대의 경보를 옮긴다.
  (알림 창구는 에이전트 서버가 없으면 502 로 끝나 사건을 남기지 않으므로 감시 로그가 유일한 기록이다)
- answer.json 에 더하는 칸
  - split: "train"(사례 카드로 에이전트에게 보여 줘도 됨) 또는 "test"(에이전트에게 보여 주지 않음)
  - watcher: 경보가 울렸는지, 어느 서비스에 울렸는지, 정답 서비스를 짚었는지
  - case_card: train 묶음에만. eval/case_cards.json 에서 옮긴다
- eval/backdata/index.json: 묶음 목록

split 규칙
- 필수 4개(SECOND_IS_TEST)는 같은 장애를 두 번 녹화한다. 첫 녹화는 train, 두 번째부터 test.
- TEST_ONLY 는 증상이 필수 장애와 비슷하지만 원인이 다른 것, 또는 장애가 아닌 것이다.
  배운 것을 외웠는지 구분했는지 보려고 처음부터 test 로 둔다.
- 나머지는 train.

쓰는 법
    python eval/finalize.py <감시 로그 파일>
감시 로그는 kubectl -n incident-agent logs deploy/incident-watcher > watcher.log 로 받는다.
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

EVAL = Path(__file__).resolve().parent
BACKDATA = EVAL / "backdata"
SECOND_IS_TEST = {"payment-failure", "product-catalog-lock", "kafka-queue", "db-down"}
TEST_ONLY = {"normal", "product-catalog-failure", "payment-unreachable", "payment-down", "kafka-consumer-dead", "traffic-flood"}
BEFORE = timedelta(minutes=2)  # 켜기 전 평소 상태 기록 구간
AFTER = timedelta(minutes=5)   # 끈 뒤 복구 확인 구간
LINE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),\d+ \w+ .*\(([\w-]+) (span_[\w]+)\)")


def ts(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ")


def parse_watcher(text: str) -> list[dict]:
    out = []
    for line in text.splitlines():
        m = LINE.match(line)
        if m:
            out.append({"at": datetime.strptime(m[1], "%Y-%m-%d %H:%M:%S"), "service": m[2], "rule": m[3], "line": line})
    return out


def split_of(scenario: str, nth: int) -> str:
    if scenario in TEST_ONLY:
        return "test"
    if scenario in SECOND_IS_TEST:
        return "train" if nth == 0 else "test"
    return "train"


def finalize(watcher_text: str, cards: dict) -> list[dict]:
    alerts = parse_watcher(watcher_text)
    index = []
    for sdir in sorted(p for p in BACKDATA.iterdir() if p.is_dir()):
        runs = sorted(p for p in sdir.iterdir() if (p / "answer.json").exists())
        for nth, run in enumerate(runs):
            ans = json.loads((run / "answer.json").read_text(encoding="utf-8"))
            on, off = ts(ans["fault_on_at"]), ts(ans["fault_off_at"])
            mine = [a for a in alerts if on - BEFORE <= a["at"] <= off + AFTER]
            while_on = [a for a in mine if on <= a["at"] <= off]
            (run / "alert.json").write_text(json.dumps({
                "source": "incident-watcher 로그 (알림 창구는 에이전트 서버가 없어 502, 사건 기록 없음)",
                "window": [(on - BEFORE).isoformat() + "Z", (off + AFTER).isoformat() + "Z"],
                "alerts": [{"at": a["at"].isoformat() + "Z", "service": a["service"], "rule": a["rule"]} for a in mine],
            }, ensure_ascii=False, indent=1), encoding="utf-8")
            fired = sorted({f"{a['service']} {a['rule']}" for a in while_on})
            first = min((a["at"] for a in while_on), default=None)
            ans["split"] = split_of(sdir.name, nth)
            ans["recording"] = nth + 1
            ans["watcher_fired"] = bool(while_on)
            ans["watcher"] = {
                "fired_while_on": fired,
                "first_alert_after_s": int((first - on).total_seconds()) if first else None,
                "caught_culprit": any(a["service"] == ans.get("culprit") for a in while_on),
            }
            if ans["split"] == "train" and sdir.name in cards:
                ans["case_card"] = cards[sdir.name]
            else:
                ans.pop("case_card", None)
            (run / "answer.json").write_text(json.dumps(ans, ensure_ascii=False, indent=1), encoding="utf-8")
            index.append({"scenario": sdir.name, "recording": nth + 1, "split": ans["split"],
                          "path": run.relative_to(BACKDATA).as_posix(), "culprit": ans.get("culprit"),
                          "traps": ans.get("traps", []), "fault_on_at": ans["fault_on_at"],
                          "watcher_fired": ans["watcher_fired"], "watcher_caught_culprit": ans["watcher"]["caught_culprit"]})
    (BACKDATA / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    return index


def main() -> None:
    cards = json.loads((EVAL / "case_cards.json").read_text(encoding="utf-8"))
    index = finalize(Path(sys.argv[1]).read_text(encoding="utf-8"), cards)
    for r in index:
        print(f"{r['split']:5} {r['scenario']:24} #{r['recording']} 경보 {'O' if r['watcher_fired'] else 'X'} 정답 서비스 경보 {'O' if r['watcher_caught_culprit'] else 'X'}")


if __name__ == "__main__":
    main()

"""저장된 조사 결과를 정답지로 채점해 점수표를 찍는다.

실행 (저장소 루트에서): python eval/grade.py [결과 폴더, 기본 eval/runs]
  1. 전체 점수표: eval/scoreboard.py (노션 합격 기준). 지휘관이 가짜인 동안은 가짜 답을 채점하는 셈이다
  2. 담당 AI 점수: eval/agent_grade.py. 담당 AI 보고의 1순위 의심 원인이 정답인지
"""

import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "agent")]

from eval import answers, runs, scoreboard  # noqa: E402
from eval.agent_grade import check_agent  # noqa: E402
from eval.grader import grade_run  # noqa: E402

AGENTS = ("service", "dependency", "infra")


def grade_folder(folder: Path):
    grades, per_agent, lines = [], defaultdict(lambda: defaultdict(list)), []
    for scenario, events, path in runs.load_all(folder):
        answer, _ = answers.load(scenario)
        grades.append(grade_run(events, answer))
        for agent in AGENTS:
            j = check_agent(events, answer, agent)
            per_agent[scenario][agent].append(j)
            lines.append(f"  {path.name} {agent}: {j.verdict} ({j.detail})")
    return grades, per_agent, lines


def render_agents(per_agent) -> str:
    out = ["담당 AI 점수 (1순위 의심 원인이 정답인 횟수 / 해당 없음을 뺀 실행 횟수)"]
    for scenario, by_agent in sorted(per_agent.items()):
        cells = []
        for agent in AGENTS:
            js = by_agent[agent]
            ok = sum(j.verdict == "pass" for j in js)
            unknown = sum(j.verdict == "unverifiable" for j in js)
            na = sum(j.verdict == "n/a" for j in js)
            notes = [f"보고 없음 {unknown}"] * bool(unknown) + [f"해당 없음 {na}"] * bool(na)
            cells.append(f"{agent} {ok}/{len(js) - na}" + (f" ({', '.join(notes)})" if notes else ""))
        out.append(f"  {scenario}: " + ", ".join(cells))
    return "\n".join(out)


def main() -> None:
    main_for(Path(sys.argv[1]) if len(sys.argv) > 1 else runs.RUNS_DIR)


def main_for(folder: Path) -> None:
    grades, per_agent, lines = grade_folder(folder)
    if not grades:
        print(f"{folder} 에 저장된 조사 결과가 없습니다")
        return
    print(scoreboard.render(scoreboard.summarize(grades)))
    print()
    print(render_agents(per_agent))
    print("\n실행별")
    print("\n".join(lines))


if __name__ == "__main__":
    main()

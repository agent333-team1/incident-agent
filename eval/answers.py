"""정답지 파일(eval/answers/*.json) 읽기.

한 파일 = 시나리오 하나. 에이전트 도구는 이 폴더를 읽지 않는다.
  scenario          시나리오 이름 (파일 이름과 같게)
  description       사람이 읽는 설명
  flag              장애를 켜고 끄는 flagd 플래그 {name, on, off}. 반복 실험 스크립트가 쓴다
  fault             flagd 가 아닌 장애(파드 개수 바꾸기 등) {kind, namespace, deployment, to, back}. flag 와 둘 중 하나는 있어야 한다
  culprit           근본 원인 서비스 (원인 불확실 시나리오는 null)
  traps             원인으로 지목하면 안 되는 서비스들 (모르면 null)
  expect_uncertain  핵심 기록을 지운 시나리오라 "원인 불확실"이 정답이면 true
  aliases           (선택) culprit 과 같은 것을 가리키는 다른 이름들 (예: ["postgresql"]). 이름 전체가 같아야 맞다고 본다
  owners            (선택) 원인을 찾아야 할 담당들 (service, dependency, infra). 없으면 모든 담당을 원인 기준으로 채점
"""

import json
from pathlib import Path

from eval.grader import Answer

ANSWERS_DIR = Path(__file__).resolve().parent / "answers"


def read(path: str | Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if "scenario" not in data:
        raise ValueError(f"{path}: scenario 칸이 없습니다")
    if "flag" not in data and "fault" not in data:
        raise ValueError(f"{path}: flag 나 fault 칸이 없습니다")
    return data


AGENTS = ("service", "dependency", "infra")


def to_answer(data: dict) -> Answer:
    traps, owners = data.get("traps"), data.get("owners")
    if owners is not None and (unknown := [o for o in owners if o not in AGENTS]):
        raise ValueError(f"{data['scenario']}: owners 에 모르는 담당이 있습니다: {', '.join(unknown)}")
    return Answer(scenario=data["scenario"], culprit=data.get("culprit"),
                  traps=tuple(traps) if traps is not None else None,
                  expect_uncertain=bool(data.get("expect_uncertain", False)),
                  owners=tuple(owners) if owners is not None else None,
                  aliases=tuple(data.get("aliases") or ()))


def load(scenario: str, folder: Path = ANSWERS_DIR) -> tuple[Answer, dict]:
    """시나리오 이름으로 정답지를 읽는다. (채점용 Answer, 파일 내용 전체)"""
    data = read(folder / f"{scenario}.json")
    if data["scenario"] != scenario:
        raise ValueError(f"{scenario}.json 의 scenario 가 {data['scenario']} 입니다")
    return to_answer(data), data

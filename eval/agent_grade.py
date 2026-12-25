"""담당 AI 보고만 따로 채점한다.

지휘관(commander)이 아직 가짜일 때도 담당 AI 가 원인을 맞혔는지 볼 수 있게 한다.
보고의 의심 원인(suspects) 중 가장 확신이 높은 것의 서비스 이름을 정답과 비교한다.
의심 원인 문구는 "<서비스>: <무엇이 어떻게 실패>" 모양이다 (prompts/service.md 의 약속). 다른 담당은 첫 낱말을 서비스로 본다.
정답지에 owners(원인을 찾아야 할 담당)가 있으면, 거기 없는 담당이 high/medium 의심 원인 없이 보고했을 때 n/a 로 본다.
엉뚱한 서비스를 high/medium 으로 짚으면 owners 와 상관없이 fail 이다 (지휘관을 헷갈리게 하므로).
"""

import re
from collections.abc import Sequence

import schemas as s
from eval.grader import Answer, Judgment, of_type, same

RANK = {"high": 0, "medium": 1, "low": 2}


def service_of(cause: str) -> str:
    """문구 맨 앞의 서비스 이름. 약속 모양("payment: ...")이 아니어도 첫 낱말("payment 자체 오류")을 쓴다."""
    m = re.match(r"\s*([A-Za-z0-9_.-]+)", cause)
    return m.group(1) if m else cause.strip()


def check_agent(events: Sequence[s.Event], answer: Answer, agent: str) -> Judgment:
    """agent 의 마지막 보고에서 high/medium 의심 원인 1순위가 정답 서비스인지."""
    key = f"{agent}_suspect"
    reports = [e.report for e in of_type(events, s.AgentDone) if e.report.agent == agent]
    if not reports:
        return Judgment(key, "unverifiable", f"{agent} 보고가 없다")
    picks = sorted((x for x in reports[-1].suspects if x.confidence != "low"), key=lambda x: RANK[x.confidence])
    if answer.expect_uncertain:
        high = [x for x in picks if x.confidence == "high"]
        return Judgment(key, "fail" if high else "pass",
                        f"원인 불확실 시나리오인데 high 로 {service_of(high[0].cause)} 지목" if high else "high 지목 없음")
    if not picks:
        if answer.owners is not None and agent not in answer.owners:
            return Judgment(key, "n/a", f"{agent} 몫의 장애가 아니고 의심 원인도 없다 (맞게 봄)", None)
        return Judgment(key, "fail", "high/medium 의심 원인이 없다", None)
    top = picks[0]
    name = service_of(top.cause)
    if same(name, answer.culprit):
        return Judgment(key, "pass", f"{top.confidence} 로 {name} 지목 (정답)", top.confidence)
    if answer.traps and any(same(name, t) for t in answer.traps):
        return Judgment(key, "fail", f"함정 {name} 을(를) {top.confidence} 로 지목", top.confidence)
    return Judgment(key, "fail", f"정답 {answer.culprit}, 응답 {name} ({top.confidence})", top.confidence)

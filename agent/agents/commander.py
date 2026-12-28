"""지휘관 AI. 세 담당의 보고를 모아 원인을 정할지, 재조사할지, 원인 불확실로 넘길지 정하고 복구안을 낸다.

    보고 + 기록  →  AI 판단 한 번 (도구 없음)  →  코드가 검사  →  Decision
    원인 + 반려된 안  →  AI 한 번  →  코드가 검사  →  복구안(Plan)

- 프롬프트: prompts/common.md(공통 규칙) + prompts/commander.md(판단) / prompts/commander_plan.md(복구안)
- AI 가 지킬 규칙을 코드가 한 번 더 지킨다. 지어낸 기록 ID 는 지우고, 근거가 2개가 안 되면 원인을 정하지 않는다.
  재조사 횟수가 남지 않았으면 재조사하지 않는다. 점검 항목(checks)은 AI 가 아니라 코드가 채운다.
- OPENAI_API_KEY 가 없거나 COMMANDER_AGENT=fake 이면 enabled() 가 False 라서 graph.py 가 예전 규칙대로 돈다.
  AI 호출이 실패해도 decide()/plan() 이 None 을 돌려주므로 조사는 멈추지 않고 예전 규칙으로 이어 간다.
- OPENAI_BASE_URL 을 주면 OpenAI 호환 서버(예: Ollama)로 보낸다. 모델은 OPENAI_MODEL (기본 gpt-4.1-mini).
"""

import asyncio
import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal, Protocol

import schemas as s

log = logging.getLogger("commander")

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"
TIMEOUT = float(os.getenv("COMMANDER_TIMEOUT", "60"))  # AI 한 번 기다리는 최대 초
AGENTS: tuple[s.AgentName, ...] = ("service", "dependency", "infra")
# 부른 쪽 요청 기록은 불린 쪽 오류보다 늘 몇 밀리초 먼저 시작된다. 이 안의 차이는 동시에 일어난 것으로 본다
SAME_TIME = timedelta(seconds=1)
CHECK_NAMES = ("원인에 근거 2개 이상", "시간 순서가 맞음", "함정 후보를 근거로 뺌", "근거 기록 ID가 실제로 있음")


class ChatClient(Protocol):
    """openai.AsyncOpenAI 의 chat.completions.create 만 쓴다. 테스트에서는 가짜로 바꾼다."""

    async def create(self, **kwargs: Any) -> Any: ...


def enabled() -> bool:
    """진짜 AI 를 쓸지. 키가 없거나 COMMANDER_AGENT=fake 이면 예전 규칙을 쓴다."""
    return bool(os.getenv("OPENAI_API_KEY")) and os.getenv("COMMANDER_AGENT", "real") != "fake"


def default_client() -> ChatClient:
    from openai import AsyncOpenAI

    return AsyncOpenAI().chat.completions


@dataclass
class Decision:
    kind: Literal["diagnose", "retry", "uncertain"]
    thought: str = ""
    diagnosis: s.Diagnosis | None = None
    retry_agent: s.AgentName | None = None
    question: str = ""
    candidates: list[s.Candidate] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)  # 코드가 고치거나 막은 것. 로그로 남긴다


# ---- AI 가 쓰는 모양 ----

_IDS = {"type": "array", "items": {"type": "string"}, "description": "받은 기록 ID 그대로"}
_STR = {"type": "string"}


def _obj(props: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def _nullable(schema: dict[str, Any]) -> dict[str, Any]:
    return {"anyOf": [schema, {"type": "null"}]}


DECISION_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "commander_decision",
        "strict": True,
        "schema": _obj({
            "thought": _STR,
            "decision": {"type": "string", "enum": ["diagnose", "retry", "uncertain"]},
            "diagnosis": _nullable(_obj({
                "cause": _STR,
                "target": _STR,
                "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                "evidence_ids": _IDS,
                "chain": {"type": "array", "items": _STR},
                "timeline": {"type": "array", "items": _obj({
                    "at": {"type": "string", "description": "시간대가 있는 ISO 시각"},
                    "text": _STR,
                    "role": {"type": "string", "enum": ["cause", "symptom", "unrelated", "action"]},
                    "evidence_id": {"type": ["string", "null"]},
                })},
                "ruled_out": {"type": "array", "items": _obj({
                    "cause": _STR,
                    "reason": _STR,
                    "evidence_ids": _IDS,
                    "found_by": {"type": "string", "enum": ["service", "dependency", "infra", "extra"]},
                })},
            })),
            "retry": _nullable(_obj({
                "agent": {"type": "string", "enum": list(AGENTS)},
                "question": _STR,
            })),
            "candidates": {"type": "array", "items": _obj({
                "cause": _STR, "support": _STR, "against": _STR, "ruled_out": {"type": "boolean"},
            })},
        }),
    },
}

PLAN_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "recovery_plan",
        "strict": True,
        "schema": _obj({
            "title": _STR, "effect": _STR, "risk": _STR, "undo": _STR, "reason": _STR,
            "other_options": {"type": "array", "items": _STR},
        }),
    },
}


# ---- AI 에게 주는 글 ----


def _prompt(name: str) -> str:
    return (PROMPTS / "common.md").read_text(encoding="utf-8") + "\n\n" + (PROMPTS / name).read_text(encoding="utf-8")


def _record_line(r: s.Record) -> dict[str, Any]:
    return {"id": r.id, "source": r.source, "at": r.at.isoformat(), "summary": r.summary}


def decision_task(alert: s.Alert, reports: list[s.AgentReport], records: list[s.Record],
                  retries: list[s.Retry], retries_left: int) -> str:
    data = {
        "알림": alert.model_dump(mode="json"),
        "담당 보고 (오래된 것부터, 재조사 답 포함)": [r.model_dump(mode="json") for r in reports],
        "받은 기록": [_record_line(r) for r in records],
        "지금까지 한 재조사": [r.model_dump(mode="json") for r in retries],
        "남은 재조사 횟수": retries_left,
    }
    note = "" if retries_left else "\n남은 재조사 횟수가 0 이므로 retry 는 고를 수 없다."
    return "다음 자료로 판단하라. 기록 ID 는 '받은 기록'과 보고에 나온 것만 쓴다." + note + "\n\n" + json.dumps(
        data, ensure_ascii=False, indent=1)


def plan_task(alert: s.Alert, diagnosis: s.Diagnosis, rejected: list[dict[str, str]]) -> str:
    data = {
        "알림": alert.model_dump(mode="json"),
        "원인": diagnosis.model_dump(mode="json", include={"cause", "target", "chain", "evidence_ids"}),
        "반려된 복구안": rejected,
    }
    return "다음 원인에 대한 복구안 하나를 내라.\n\n" + json.dumps(data, ensure_ascii=False, indent=1)


# ---- AI 부르기 ----


async def _ask(client: ChatClient | None, model: str | None, system: str, user: str,
               response_format: dict[str, Any]) -> dict[str, Any]:
    client = client or default_client()
    response = await asyncio.wait_for(client.create(
        model=model or os.getenv("OPENAI_MODEL", "gpt-4.1-mini"),
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        response_format=response_format,
    ), TIMEOUT)
    return json.loads(response.choices[0].message.content or "{}")


async def decide(alert: s.Alert, reports: list[s.AgentReport], records: list[s.Record], retries: list[s.Retry],
                 max_retries: int, *, client: ChatClient | None = None, model: str | None = None) -> Decision | None:
    """AI 에게 판단을 받아 검사한 결과를 돌려준다. AI 호출이 실패하면 None (부른 쪽이 예전 규칙을 쓴다)."""
    left = max(max_retries - len(retries), 0)
    try:
        draft = await _ask(client, model, _prompt("commander.md"),
                           decision_task(alert, reports, records, retries, left), DECISION_FORMAT)
    except Exception as error:  # 네트워크, 키, 한도, 시간 초과, 깨진 JSON 모두 예전 규칙으로 넘긴다
        log.warning("지휘관 AI 호출 실패, 규칙으로 판단: %r", error)
        return None
    decision = check_decision(draft, alert, reports, records, retries, left)
    if decision.problems:
        log.info("지휘관 AI 판단을 고침: %s", "; ".join(decision.problems))
    return decision


async def plan(alert: s.Alert, diagnosis: s.Diagnosis, rejected: list[dict[str, str]], *,
               client: ChatClient | None = None, model: str | None = None) -> tuple[s.Plan, list[str]] | None:
    """복구안을 받는다. 실패하거나 빈 칸이 있으면 None."""
    try:
        draft = await _ask(client, model, _prompt("commander_plan.md"), plan_task(alert, diagnosis, rejected),
                           PLAN_FORMAT)
        options = [str(o) for o in draft.pop("other_options", []) if str(o).strip()][:3]
        result = s.Plan(**{k: str(draft.get(k, "")).strip() for k in ("title", "effect", "risk", "undo", "reason")})
    except Exception as error:
        log.warning("복구안 AI 호출 실패, 준비된 안을 씀: %r", error)
        return None
    if not all((result.title, result.effect, result.risk, result.undo, result.reason)):
        log.warning("복구안에 빈 칸이 있어 준비된 안을 씀")
        return None
    if any(result.title == r.get("title") for r in rejected):
        log.warning("반려된 복구안을 다시 냄, 준비된 안을 씀")
        return None
    return result, options


# ---- 코드가 검사하는 것 ----


def known_ids(reports: list[s.AgentReport], records: list[s.Record]) -> set[str]:
    """근거로 쓸 수 있는 기록 ID. 받은 기록과, 담당이 이미 검사해서 보고에 남긴 ID."""
    ids = {r.id for r in records}
    for report in reports:
        ids.update(i for x in report.suspects for i in x.evidence_ids)
        ids.update(i for x in report.ruled_out for i in x.evidence_ids)
    return ids


def _time(value: Any) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return at if at.tzinfo else None


def _latest(reports: list[s.AgentReport]) -> list[s.AgentReport]:
    return list({r.agent: r for r in reports}.values())


def fallback_candidates(reports: list[s.AgentReport]) -> list[s.Candidate]:
    """AI 가 후보를 주지 않았을 때 보고에서 만든다."""
    out = [s.Candidate(cause=x.cause, support=f"{r.agent} 담당 보고 (확신 {x.confidence})",
                       against="; ".join(r.unknowns) or "근거가 서로 다른 기록 2개에 이르지 못함", ruled_out=False)
           for r in _latest(reports) for x in r.suspects]
    out += [s.Candidate(cause=x.cause, support="", against=x.reason, ruled_out=True)
            for r in _latest(reports) for x in r.ruled_out]
    return out or [s.Candidate(cause="원인 후보 없음", support="", against="담당 보고에 의심 원인이 없음",
                               ruled_out=False)]


def _uncertain(thought: str, draft_candidates: list[dict[str, Any]], reports: list[s.AgentReport],
               problems: list[str]) -> Decision:
    candidates = []
    for c in draft_candidates or []:
        try:
            candidates.append(s.Candidate(**c))
        except Exception:
            problems.append("모양이 틀린 후보를 뺌")
    return Decision("uncertain", thought, candidates=candidates or fallback_candidates(reports), problems=problems)


AGENT_WORDS: dict[str, s.AgentName] = {"서비스": "service", "의존성": "dependency", "인프라": "infra"}


def _who(unknown: str, reporter: s.AgentName) -> s.AgentName:
    """이 '확인하지 못한 것'을 물을 담당. "서비스 담당 확인 필요"처럼 다른 담당을 적었으면 그 담당, 아니면 적은 담당."""
    if "담당" in unknown:
        named = [(unknown.index(word), agent) for word, agent in AGENT_WORDS.items()
                 if word in unknown and agent != reporter]
        if named:
            return min(named)[1]
    return reporter


def _fallback_retry(thought: str, reports: list[s.AgentReport], retries: list[s.Retry],
                    problems: list[str]) -> Decision:
    """원인을 정하지 못했는데 재조사 횟수가 남았으면, 확인하지 못한 것을 답할 수 있는 담당에게 묻는다.
    같은 담당에게 두 번 묻지 않는다. 말만 바뀐 같은 답이 돌아와 횟수만 쓰기 때문이다 (#59, run-011)."""
    asked = {r.agent for r in retries}
    for report in reversed(_latest(reports)):
        for unknown in report.unknowns:
            agent = _who(unknown, report.agent)
            if agent not in asked and not unknown.startswith("[검증 실패]"):
                return Decision("retry", thought, retry_agent=agent, question=f"기록으로 확인해 주세요: {unknown}",
                                problems=problems)
    return _uncertain(thought, [], reports, problems)


def check_diagnosis(draft: dict[str, Any], alert: s.Alert, ids: set[str], problems: list[str],
                    suspected: set[str] = frozenset()) -> s.Diagnosis | None:
    """AI 가 쓴 원인을 검사해 Diagnosis 로 만든다. 원인으로 정할 수 없으면 None."""
    cause, target = str(draft.get("cause") or "").strip().rstrip("."), str(draft.get("target") or "").strip()
    if not cause or not target:
        problems.append("원인이나 대상 프로그램이 비어 있음")
        return None
    raw_ids = [str(i) for i in draft.get("evidence_ids") or []]
    evidence = list(dict.fromkeys(i for i in raw_ids if i in ids))
    made_up = [i for i in raw_ids if i not in ids]
    if made_up:
        problems.append(f"없는 기록 ID 를 뺌: {', '.join(made_up)}")

    timeline: list[s.TimelineItem] = []
    for item in draft.get("timeline") or []:
        at = _time(item.get("at"))
        if at is None:
            problems.append(f"시각을 읽지 못한 시간순 항목을 뺌: {item.get('text')}")
            continue
        eid = item.get("evidence_id")
        if eid is not None and eid not in ids:
            problems.append(f"시간순 항목의 없는 기록 ID 를 지움: {eid}")
            eid = None
        timeline.append(s.TimelineItem(at=at, text=str(item.get("text") or ""), role=item.get("role", "symptom"),
                                       evidence_id=eid))
    if not any(x.role == "symptom" for x in timeline):
        timeline.append(s.TimelineItem(at=alert.fired_at, text=f"{alert.service} {alert.rule} 알림", role="symptom"))
    timeline.sort(key=lambda x: x.at)

    ruled_out: list[s.RuledOutBy] = []
    for item in draft.get("ruled_out") or []:
        kept = [i for i in item.get("evidence_ids") or [] if i in ids]
        if kept:
            ruled_out.append(s.RuledOutBy(cause=item["cause"], reason=item["reason"], evidence_ids=kept,
                                          found_by=item["found_by"]))
        else:
            problems.append(f"근거 없는 배제 항목을 뺌: {item.get('cause')}")

    # 제외한 원인이나 관계없는 일의 기록은 원인의 근거가 될 수 없다. 근거 개수를 채우려고 넣은 것으로 본다.
    # 다만 담당이 의심 근거로 낸 기록과 원인 항목에 붙은 기록은 다른 후보를 빼는 데도 쓰일 수 있어 남긴다
    unrelated = {i for x in ruled_out for i in x.evidence_ids}
    unrelated |= {x.evidence_id for x in timeline if x.role == "unrelated" and x.evidence_id}
    unrelated -= suspected | {x.evidence_id for x in timeline if x.role == "cause" and x.evidence_id}
    if unrelated & set(evidence):
        problems.append(f"제외하거나 관계없다고 한 기록을 근거에서 뺌: {', '.join(sorted(unrelated & set(evidence)))}")
        evidence = [i for i in evidence if i not in unrelated]

    causes = [x.at for x in timeline if x.role == "cause"]
    symptoms = [x.at for x in timeline if x.role == "symptom"]
    in_order = bool(causes) and min(causes) <= min(symptoms) + SAME_TIME
    checks = dict(zip(CHECK_NAMES, (len(evidence) >= 2, in_order, bool(ruled_out), not made_up)))

    # 근거가 2개가 안 되거나 원인이 증상보다 늦으면 원인으로 정하지 않는다 (common.md 의 high 기준)
    if not checks["원인에 근거 2개 이상"]:
        problems.append(f"근거가 {len(evidence)}개라 원인으로 정하지 않음")
        return None
    if not in_order:
        problems.append("원인이 증상보다 먼저 나타나지 않아 원인으로 정하지 않음")
        return None
    if draft.get("confidence") != "high":
        problems.append(f"확신이 {draft.get('confidence')} 라 원인으로 정하지 않음")
        return None
    chain = [str(c) for c in draft.get("chain") or [] if str(c).strip()] or [cause]
    return s.Diagnosis(cause=cause, target=target, confidence="high", evidence_ids=evidence, chain=chain,
                       timeline=timeline, ruled_out=ruled_out,
                       checks=[s.Check(name=n, passed=p) for n, p in checks.items()])


def check_decision(draft: dict[str, Any], alert: s.Alert, reports: list[s.AgentReport], records: list[s.Record],
                   retries: list[s.Retry], retries_left: int) -> Decision:
    """AI 의 판단을 규칙에 맞는지 검사한다. 맞지 않으면 더 조심스러운 쪽(재조사 → 원인 불확실)으로 바꾼다."""
    problems: list[str] = []
    thought = str(draft.get("thought") or "")
    kind = draft.get("decision")

    if kind == "diagnose":
        suspected = {i for r in reports for x in r.suspects for i in x.evidence_ids}
        diagnosis = check_diagnosis(draft.get("diagnosis") or {}, alert, known_ids(reports, records), problems,
                                    suspected)
        if diagnosis:
            return Decision("diagnose", thought, diagnosis=diagnosis, problems=problems)
        if retries_left:
            return _fallback_retry(thought, reports, retries, problems)
        return _uncertain(thought, draft.get("candidates") or [], reports, problems)

    if kind == "retry":
        ask = draft.get("retry") or {}
        agent, question = ask.get("agent"), str(ask.get("question") or "").strip()
        if not retries_left:
            problems.append("재조사 횟수가 남지 않아 원인 불확실로 넘김")
        elif agent not in AGENTS or not question:
            problems.append("재조사 대상이나 질문이 비어 있음")
            return _fallback_retry(thought, reports, retries, problems)
        elif question in {r.question for r in retries}:
            problems.append("이미 한 질문이라 원인 불확실로 넘김")
        else:
            return Decision("retry", thought, retry_agent=agent, question=question, problems=problems)
        return _uncertain(thought, draft.get("candidates") or [], reports, problems)

    if kind != "uncertain":
        problems.append(f"알 수 없는 판단: {kind}")
    return _uncertain(thought, draft.get("candidates") or [], reports, problems)


# ---- 보고서 ----


def report(alert: s.Alert, diagnosis: s.Diagnosis | None, candidates: list[s.Candidate], action: str, result: str,
           tool_calls: int, retries: int) -> s.Report:
    """끝난 조사를 보고서로 정리한다. AI 를 부르지 않고 판단 결과로만 만든다."""
    when = alert.fired_at.strftime("%H:%M")
    if diagnosis:
        summary = f"{when} {alert.service} {alert.rule} 알림이 왔다. {diagnosis.cause}. 조치: {action}."
        return s.Report(title=f"{alert.service} {alert.rule}", summary=summary, timeline=diagnosis.timeline,
                        cause=diagnosis.cause, evidence_ids=diagnosis.evidence_ids, ruled_out=diagnosis.ruled_out,
                        action=action, result=result, tool_calls=tool_calls, retries=retries)
    left = [c.cause for c in candidates if not c.ruled_out]
    summary = (f"{when} {alert.service} {alert.rule} 알림이 왔다. 기록이 부족해 원인을 정하지 못했다."
               + (f" 남은 후보: {', '.join(left)}." if left else "") + f" 조치: {action}.")
    timeline = [s.TimelineItem(at=alert.fired_at, text=f"{alert.service} {alert.rule} 알림", role="symptom")]
    return s.Report(title=f"{alert.service} {alert.rule}", summary=summary, timeline=timeline, cause=None,
                    evidence_ids=[], ruled_out=[], action=action, result=result, tool_calls=tool_calls,
                    retries=retries)

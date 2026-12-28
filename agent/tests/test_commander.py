"""지휘관 AI 테스트. 진짜 OpenAI 없이 정해 둔 응답으로 돈다.

    cd agent && .venv/bin/python -m unittest tests.test_commander -v
"""

import json
import os
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("FAKE_DELAY", "0.001")

import fake  # noqa: E402
import graph  # noqa: E402
import schemas as s  # noqa: E402
from agents import commander as brain  # noqa: E402

ALERT = fake.ALERT
RECORDS = [fake.ERR, fake.PAY, fake.PAYLOG, fake.KAFKA, fake.POD, fake.CPU, fake.TRAFFIC]
REPORTS = [
    s.AgentReport(agent="service", conclusion="checkout 실패는 payment 호출에서 남", unknowns=[],
                  suspects=[s.Suspect(cause="payment 오류", confidence="medium", evidence_ids=[fake.ERR.id])],
                  ruled_out=[]),
    s.AgentReport(agent="dependency", conclusion="payment 실패율 51%", unknowns=["payment 실패 이유"],
                  suspects=[s.Suspect(cause="payment 오류", confidence="medium", evidence_ids=[fake.PAY.id])],
                  ruled_out=[s.RuledOut(cause="Kafka 밀림", reason="평소 범위", evidence_ids=[fake.KAFKA.id])]),
]


def diagnose(**change):
    diagnosis = {
        "cause": "payment 실패율이 14:05부터 51%로 올라 주문이 실패했다", "target": "payment", "confidence": "high",
        "evidence_ids": [fake.PAY.id, fake.PAYLOG.id, fake.ERR.id],
        "chain": ["payment 실패율 51%", "결제 호출 실패", "주문 실패"],
        "timeline": [
            {"at": "2026-12-17T14:07:00+09:00", "text": "주문 실패율 알림", "role": "symptom", "evidence_id": None},
            {"at": "2026-12-17T14:05:00+09:00", "text": "payment 실패율 51%", "role": "cause",
             "evidence_id": fake.PAY.id},
            {"at": "2026-12-17T14:02:00+09:00", "text": "recommendation 재시작", "role": "unrelated",
             "evidence_id": fake.POD.id},
        ],
        "ruled_out": [{"cause": "Kafka 밀림", "reason": "평소 범위", "evidence_ids": [fake.KAFKA.id],
                       "found_by": "dependency"}],
    }
    diagnosis.update(change)
    return {"thought": "근거 3개가 payment 를 가리킨다", "decision": "diagnose", "diagnosis": diagnosis,
            "retry": None, "candidates": []}


def retry(agent="dependency", question="14:00 이전 payment 실패율을 확인해 주세요"):
    return {"thought": "이유가 비어 있다", "decision": "retry", "diagnosis": None,
            "retry": {"agent": agent, "question": question}, "candidates": []}


PLAN = {"title": "payment 설정 되돌리기", "effect": "결제 실패가 멈춤", "risk": "몇 초간 결제 끊김",
        "undo": "지금 설정을 다시 적용", "reason": "실패가 payment 안에서만 남", "other_options": ["payment 재시작"]}


class FakeClient:
    """chat.completions 대신. 정해 둔 답을 차례로 돌려주고 받은 요청을 남긴다."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests: list[dict] = []

    async def create(self, **kwargs):
        self.requests.append(kwargs)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        content = answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


def check(draft, reports=REPORTS, retries=(), left=2):
    return brain.check_decision(draft, ALERT, list(reports), RECORDS, list(retries), left)


class CheckDecision(unittest.TestCase):
    def test_diagnosis_kept_and_checked(self):
        d = check(diagnose())
        self.assertEqual(d.kind, "diagnose")
        self.assertEqual(d.diagnosis.target, "payment")
        self.assertTrue(all(c.passed for c in d.diagnosis.checks))
        self.assertEqual([x.role for x in d.diagnosis.timeline], ["unrelated", "cause", "symptom"])
        self.assertEqual(d.problems, [])

    def test_made_up_ids_removed(self):
        d = check(diagnose(evidence_ids=[fake.PAY.id, fake.ERR.id, "metric-made-up"]))
        self.assertEqual(d.kind, "diagnose")
        self.assertNotIn("metric-made-up", d.diagnosis.evidence_ids)
        checks = {c.name: c.passed for c in d.diagnosis.checks}
        self.assertFalse(checks["근거 기록 ID가 실제로 있음"])

    def test_one_real_id_is_not_enough(self):
        d = check(diagnose(evidence_ids=[fake.PAY.id, "made-up-1", "made-up-2"]))
        self.assertEqual(d.kind, "retry")  # 확인하지 못한 것이 남은 담당에게 묻는다
        self.assertEqual(d.retry_agent, "dependency")
        self.assertIn("payment 실패 이유", d.question)

    def timeline_with_symptom_at(self, at):
        return [
            {"at": at, "text": "checkout 이 payment 를 부름", "role": "symptom", "evidence_id": fake.ERR.id},
            {"at": "2026-12-17T14:05:00.020+09:00", "text": "payment 거절 로그", "role": "cause",
             "evidence_id": fake.PAYLOG.id},
        ]

    def test_caller_span_starting_just_before_cause_is_same_time(self):
        # 부른 쪽 요청 기록이 20밀리초 먼저 시작됐다고 순서가 틀린 것은 아니다 (#49, 결제 실패가 원인 불확실로 끝남)
        d = check(diagnose(timeline=self.timeline_with_symptom_at("2026-12-17T14:05:00+09:00")))
        self.assertEqual(d.kind, "diagnose")

    def test_symptom_seconds_before_cause_is_rejected(self):
        d = check(diagnose(timeline=self.timeline_with_symptom_at("2026-12-17T14:04:58+09:00")))
        self.assertEqual(d.kind, "retry")
        self.assertIn("원인이 증상보다 먼저 나타나지 않아 원인으로 정하지 않음", d.problems)

    def test_unrelated_records_do_not_count(self):
        # 진짜 AI 가 실제로 낸 답: 관계없다고 한 Kafka·CPU 기록으로 근거 개수를 채웠다
        timeline = [
            {"at": "2026-12-17T14:06:00+09:00", "text": "실패한 주문은 payment 호출에서 멈춤", "role": "cause",
             "evidence_id": fake.ERR.id},
            {"at": "2026-12-17T14:07:00+09:00", "text": "Kafka 평소 범위", "role": "unrelated",
             "evidence_id": fake.KAFKA.id},
            {"at": "2026-12-17T14:07:00+09:00", "text": "CPU 여유", "role": "unrelated", "evidence_id": fake.CPU.id},
        ]
        ruled_out = [{"cause": "서버 자원 부족", "reason": "여유 있음", "evidence_ids": [fake.CPU.id],
                      "found_by": "infra"}]
        d = check(diagnose(evidence_ids=[fake.ERR.id, fake.KAFKA.id, fake.CPU.id], timeline=timeline,
                           ruled_out=ruled_out), left=0)
        self.assertEqual(d.kind, "uncertain")
        self.assertTrue(any("관계없다고 한 기록" in p for p in d.problems))

    def test_shared_record_stays_as_evidence(self):
        # 실패한 주문이 payment 에서 멈춘 기록은 payment 의 근거이면서 recommendation 을 빼는 근거이기도 하다
        ruled_out = [{"cause": "recommendation 재시작", "reason": "주문 경로에 없음",
                      "evidence_ids": [fake.POD.id, fake.ERR.id], "found_by": "infra"}]
        d = check(diagnose(ruled_out=ruled_out))
        self.assertEqual(d.kind, "diagnose")
        self.assertIn(fake.ERR.id, d.diagnosis.evidence_ids)

    def test_medium_is_not_a_diagnosis(self):
        self.assertNotEqual(check(diagnose(confidence="medium")).kind, "diagnose")

    def test_cause_after_symptom_is_not_a_diagnosis(self):
        timeline = [{"at": "2026-12-17T14:09:00+09:00", "text": "payment 실패", "role": "cause",
                     "evidence_id": fake.PAY.id}]
        d = check(diagnose(timeline=timeline))
        self.assertNotEqual(d.kind, "diagnose")
        self.assertTrue(any("먼저" in p for p in d.problems))

    def test_no_retry_left_means_uncertain(self):
        d = check(retry(), left=0)
        self.assertEqual(d.kind, "uncertain")
        self.assertTrue(d.candidates)  # 보고에서 후보를 만든다

    def test_same_question_twice_means_uncertain(self):
        done = [s.Retry(round=1, agent="dependency", question=retry()["retry"]["question"], answer="없음")]
        self.assertEqual(check(retry(), retries=done, left=1).kind, "uncertain")

    def test_fallback_asks_the_agent_who_can_answer(self):
        # 판단이 거절되면 "서비스 담당 확인 필요"라고 적은 인프라가 아니라 서비스 담당에게 묻는다 (#59, run-013)
        infra = s.AgentReport(agent="infra", conclusion="x", suspects=[], ruled_out=[],
                              unknowns=["에러가 호출 실패인지 확인 필요(트레이스·로그, 서비스 담당)"])
        d = check(diagnose(confidence="medium"), reports=[infra])
        self.assertEqual((d.kind, d.retry_agent), ("retry", "service"))

    def test_fallback_does_not_ask_the_same_agent_twice(self):
        # 말만 조금 바뀐 같은 질문이 되풀이되지 않게 한다 (#59, run-011)
        infra = s.AgentReport(agent="infra", conclusion="x", suspects=[], ruled_out=[], unknowns=["짧은 메모리 급증 여부"])
        done = [s.Retry(round=1, agent="infra", question="기록으로 확인해 주세요: 메모리 급증을 놓쳤는지", answer="확인 못 함")]
        self.assertEqual(check(diagnose(confidence="medium"), reports=[infra], retries=done, left=1).kind, "uncertain")

    def test_retry_kept(self):
        d = check(retry(agent="infra", question="payment 파드가 14:05 전후로 재시작했는지"))
        self.assertEqual((d.kind, d.retry_agent), ("retry", "infra"))

    def test_strange_answer_means_uncertain(self):
        self.assertEqual(check({"decision": "모름"}).kind, "uncertain")

    def test_diagnose_without_retry_left_falls_to_uncertain(self):
        d = check(diagnose(confidence="low"), left=0)
        self.assertEqual(d.kind, "uncertain")


class AskAI(unittest.IsolatedAsyncioTestCase):
    async def test_error_returns_none(self):
        client = FakeClient(RuntimeError("429"))
        self.assertIsNone(await brain.decide(ALERT, REPORTS, RECORDS, [], 2, client=client))

    async def test_broken_json_returns_none(self):
        self.assertIsNone(await brain.decide(ALERT, REPORTS, RECORDS, [], 2, client=FakeClient("{깨짐")))

    async def test_prompt_and_format(self):
        client = FakeClient(diagnose())
        await brain.decide(ALERT, REPORTS, RECORDS, [], 2, client=client)
        request = client.requests[0]
        self.assertEqual(request["response_format"]["json_schema"]["name"], "commander_decision")
        self.assertNotIn("temperature", request)  # Claude 최근 모델은 400 으로 거절한다 (#25)
        self.assertIn("# 공통 규칙", request["messages"][0]["content"])
        self.assertIn("# 지휘관", request["messages"][0]["content"])
        self.assertIn(fake.PAY.id, request["messages"][1]["content"])

    async def test_plan(self):
        diagnosis = check(diagnose()).diagnosis
        made = await brain.plan(ALERT, diagnosis, [], client=FakeClient(PLAN))
        self.assertEqual(made[0].title, PLAN["title"])
        self.assertEqual(made[1], ["payment 재시작"])

    async def test_plan_rejected_again_or_blank_returns_none(self):
        diagnosis = check(diagnose()).diagnosis
        again = await brain.plan(ALERT, diagnosis, [{"title": PLAN["title"], "reason": "위험"}],
                                 client=FakeClient(PLAN))
        blank = await brain.plan(ALERT, diagnosis, [], client=FakeClient({**PLAN, "undo": " "}))
        self.assertIsNone(again)
        self.assertIsNone(blank)


class Graph(unittest.IsolatedAsyncioTestCase):
    """graph.run 전체를 지휘관 AI 자리에 가짜 응답을 넣어 돌린다. 담당은 fake.py 그대로다."""

    async def run_graph(self, client, decisions, found=True):
        events = []

        async def wait(round):
            return s.ApprovalRequest(round=round, decision=decisions[round - 1], reason="설정을 건드리기 싫다")

        with mock.patch.object(brain, "enabled", return_value=True), \
                mock.patch.object(brain, "default_client", return_value=client):
            async for event in graph.run(s.StartRequest(fake="found" if found else "uncertain"), wait):
                events.append(event)
        return events

    async def test_example_marks_only_prepared_values(self):
        events = await self.run_graph(FakeClient(diagnose(), PLAN), ["approved"])
        marked = {e.type: e.example for e in events}
        for name in ("router_decision", "tool_result", "agent_done", "extra_check_done", "recovery_checked"):
            self.assertTrue(marked[name], name)
        for name in ("analysis_done", "approval_requested", "approval_decided", "report_ready"):  # 지휘관 AI 와 사람의 것
            self.assertFalse(marked[name], name)

    async def test_diagnose_plan_recover(self):
        client = FakeClient(diagnose(), PLAN)
        events = await self.run_graph(client, ["approved"])
        types = [e.type for e in events]
        self.assertEqual(types[-1], "finished")
        self.assertEqual(events[-1].outcome, "recovered")
        analysis = next(e for e in events if e.type == "analysis_done")
        self.assertEqual(analysis.diagnosis.cause, diagnose()["diagnosis"]["cause"])
        self.assertEqual(next(e for e in events if e.type == "approval_requested").plan.title, PLAN["title"])
        report = next(e for e in events if e.type == "report_ready").report
        self.assertEqual((report.cause, report.action), (analysis.diagnosis.cause, PLAN["title"]))

    async def test_rejected_plan_goes_to_ai(self):
        second = {**PLAN, "title": "결제를 잠시 멈추고 주문 대기로 받기"}
        client = FakeClient(diagnose(), PLAN, second)
        events = await self.run_graph(client, ["rejected", "approved"])
        asked = [e.plan.title for e in events if e.type == "approval_requested"]
        self.assertEqual(asked, [PLAN["title"], second["title"]])
        self.assertIn("설정을 건드리기 싫다", client.requests[2]["messages"][1]["content"])
        self.assertEqual(events[-1].outcome, "recovered")

    async def test_retry_uses_ai_question(self):
        client = FakeClient(retry(), diagnose(), PLAN)
        events = await self.run_graph(client, ["approved"])
        asked = next(e for e in events if e.type == "retry_requested")
        self.assertEqual((asked.agent, asked.question), ("dependency", retry()["retry"]["question"]))
        self.assertEqual(next(e for e in events if e.type == "analysis_done").retries[0].question, asked.question)

    async def test_real_infra_records_and_retry_reach_commander(self):
        # 진짜 인프라 담당이 조회한 기록을 지휘관이 보고, 재조사 질문에도 진짜 인프라 담당이 답한다
        calls = []

        async def infra_run(alert, scope, write, *, round=0, question=None, prior_records=()):
            calls.append((round, question, [r.id for r in prior_records]))
            record = s.Record(id=f"infra-rec-{round}", source="prometheus", at=ALERT.fired_at, summary=f"파드 기록 {round}")
            write(s.AgentStarted(at=ALERT.fired_at, agent="infra", round=round))
            write(s.ToolResult(at=ALERT.fired_at, agent="infra", call_id=f"infra-{round}", summary="x", records=[record]))
            report = s.AgentReport(agent="infra", conclusion=f"인프라 답 {round}", suspects=[], ruled_out=[], unknowns=["x"])
            write(s.AgentDone(at=ALERT.fired_at, report=report))
            return report, 1

        ask = retry()
        ask["retry"] = {"agent": "infra", "question": "파드가 언제 꺼졌나요?"}
        client = FakeClient(ask, diagnose(), PLAN)
        with mock.patch.object(graph.infra, "enabled", return_value=True), \
                mock.patch.object(graph.infra, "run", infra_run):
            events = await self.run_graph(client, ["approved"])

        self.assertIn("파드 기록 0", client.requests[0]["messages"][1]["content"])
        self.assertIn("파드 기록 1", client.requests[1]["messages"][1]["content"])
        self.assertEqual([c[:2] for c in calls], [(0, None), (1, "파드가 언제 꺼졌나요?")])
        self.assertIn("infra-rec-0", calls[1][2])
        done = next(e for e in events if e.type == "analysis_done").retries[0]
        self.assertEqual((done.agent, done.answer), ("infra", "인프라 답 1"))

    async def test_service_retry_uses_real_agent(self):
        # 서비스 담당에게 다시 물으면 준비된 가짜 답이 아니라 진짜 담당이 답하고, 조회한 기록이 지휘관에게 간다
        calls = []

        async def service_run(alert, scope, write, *, round=0, question=None, prior_records=()):
            calls.append((round, question, [r.id for r in prior_records]))
            record = s.Record(id=f"svc-rec-{round}", source="opensearch", at=ALERT.fired_at, summary=f"서비스 기록 {round}")
            write(s.ToolResult(at=ALERT.fired_at, agent="service", call_id=f"service-{round}", summary="x", records=[record]))
            return s.AgentReport(agent="service", conclusion=f"서비스 답 {round}", suspects=[], ruled_out=[], unknowns=["x"]), 1

        client = FakeClient(retry(agent="service", question="예외 문구가 무엇인가요?"), diagnose(), PLAN)
        with mock.patch.object(graph.service, "enabled", return_value=True), \
                mock.patch.object(graph.service, "run", service_run):
            events = await self.run_graph(client, ["approved"])

        self.assertEqual([c[:2] for c in calls], [(0, None), (1, "예외 문구가 무엇인가요?")])
        self.assertIn("svc-rec-0", calls[1][2])
        self.assertIn("서비스 기록 1", client.requests[1]["messages"][1]["content"])
        done = next(e for e in events if e.type == "analysis_done").retries[0]
        self.assertEqual((done.agent, done.answer), ("service", "서비스 답 1"))

    async def test_uncertain(self):
        answer = {"thought": "기록이 비었다", "decision": "uncertain", "diagnosis": None, "retry": None,
                  "candidates": [{"cause": "payment 오류", "support": "실패가 payment 에서 남",
                                  "against": "실패 이유 기록이 없음", "ruled_out": False}]}
        events = await self.run_graph(FakeClient(answer), [])
        self.assertEqual([e.type for e in events][-3:], ["cause_uncertain", "report_ready", "finished"])
        self.assertIsNone(events[-2].report.cause)
        self.assertEqual(events[-1].outcome, "uncertain")

    async def test_diagnosis_without_records_is_blocked(self):
        # 원인 불확실 시나리오에는 payment 기록이 없다. AI 가 원인을 정해도 코드가 막고, 재조사 뒤 원인 불확실로 끝난다
        events = await self.run_graph(FakeClient(diagnose(), diagnose(), diagnose()), [], found=False)
        self.assertNotIn("analysis_done", [e.type for e in events])
        self.assertEqual(events[-1].outcome, "uncertain")

    async def test_ai_failure_falls_back_to_rules(self):
        events = await self.run_graph(FakeClient(RuntimeError("키 오류")), ["approved"])
        self.assertEqual(events[-1].outcome, "recovered")
        self.assertEqual(len(events), 28)  # 키가 없을 때와 같은 흐름

    async def test_ai_failure_is_tried_again(self):
        events = await self.run_graph(FakeClient(RuntimeError("시간 초과"), diagnose(), PLAN), ["approved"])
        self.assertFalse(next(e for e in events if e.type == "analysis_done").example)

    async def test_ai_failure_with_real_agents_never_gives_example_answer(self):
        # 진짜 담당이 조사했는데 지휘관 AI 가 실패하면 준비된 payment 결론 대신 원인 불확실로 넘긴다
        async def infra_run(alert, scope, write, **again):
            return s.AgentReport(agent="infra", conclusion="x", ruled_out=[], unknowns=["x"], suspects=[
                s.Suspect(cause="astronomy-db: 꺼짐", confidence="high", evidence_ids=["a", "b"])]), 1

        with mock.patch.object(graph.infra, "enabled", return_value=True), \
                mock.patch.object(graph.infra, "run", infra_run):
            events = await self.run_graph(FakeClient(RuntimeError("1"), RuntimeError("2")), [])
        self.assertNotIn("analysis_done", [e.type for e in events])
        found = next(e for e in events if e.type == "cause_uncertain")
        self.assertIn("astronomy-db: 꺼짐", [c.cause for c in found.candidates])
        self.assertEqual(events[-1].outcome, "uncertain")

    async def test_no_key_uses_rules(self):
        events = []

        async def wait(round):
            return s.ApprovalRequest(round=round, decision="approved")

        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": ""}):
            async for event in graph.run(s.StartRequest(fake="found"), wait):
                events.append(event)
        self.assertEqual(len(events), 28)


if __name__ == "__main__":
    unittest.main()

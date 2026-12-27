"""정답지 읽기, 담당 AI 채점, 조사 결과 저장/읽기 테스트. 서비스 이름은 예시다."""

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import schemas as s  # noqa: E402
from eval import answers, runs  # noqa: E402
from eval.agent_grade import check_agent, service_of  # noqa: E402
from eval.grader import Answer  # noqa: E402

AT = datetime(2026, 12, 20, 8, 48, tzinfo=UTC)
ANSWER = Answer("s1", culprit="payment", traps=("checkout",))


def done(agent, *suspects):
    return s.AgentDone(at=AT, report=s.AgentReport(
        agent=agent, conclusion="결론", ruled_out=[], unknowns=[],
        suspects=[s.Suspect(cause=c, confidence=conf, evidence_ids=["r1"]) for c, conf in suspects]))


def test_answer_file_in_repo_loads():
    answer, data = answers.load("payment-failure")
    assert answer.culprit == "payment" and answer.traps == ("checkout",)
    assert answer.owners == ("service", "dependency")
    assert data["flag"]["name"] == "paymentFailure"


def test_answer_file_name_must_match(tmp_path):
    (tmp_path / "a.json").write_text(json.dumps({"scenario": "b", "flag": {}, "culprit": "x"}), encoding="utf-8")
    with pytest.raises(ValueError):
        answers.load("a", tmp_path)


def test_every_answer_file_loads():
    """녹화 정답지는 flag 대신 fault(파드 개수 바꾸기 등)를 쓸 수 있다. 재생 채점이 모든 정답지를 읽어야 한다."""
    for path in sorted(answers.ANSWERS_DIR.glob("*.json")):
        if answers.read(path).get("expect_no_alert"):  # 장애 아님(normal)은 채점기용이 아니다
            continue
        answer, _ = answers.load(path.stem)
        assert answer.scenario == path.stem


def test_answer_needs_flag_or_fault(tmp_path):
    (tmp_path / "a.json").write_text(json.dumps({"scenario": "a", "culprit": "x"}), encoding="utf-8")
    with pytest.raises(ValueError):
        answers.load("a", tmp_path)
    (tmp_path / "a.json").write_text(json.dumps({"scenario": "a", "fault": {}, "culprit": "x"}), encoding="utf-8")
    assert answers.load("a", tmp_path)[0].culprit == "x"


def test_service_of_reads_prefix():
    assert service_of("payment: Charge 요청이 실패") == "payment"
    assert service_of("payment 자체 오류") == "payment"


def test_agent_pass_uses_best_confidence():
    events = [done("service", ("checkout: 주문 실패", "medium"), ("payment: Charge 실패", "high"))]
    j = check_agent(events, ANSWER, "service")
    assert j.verdict == "pass" and j.value == "high"


def test_agent_trap_and_low_only():
    assert "함정" in check_agent([done("service", ("checkout: 주문 실패", "high"))], ANSWER, "service").detail
    assert check_agent([done("service", ("payment: 실패", "low"))], ANSWER, "service").verdict == "fail"


def test_agent_without_report_is_unverifiable():
    assert check_agent([done("infra")], ANSWER, "service").verdict == "unverifiable"


def test_agent_uncertain_scenario():
    a = Answer("s2", expect_uncertain=True)
    assert check_agent([done("service", ("payment: 실패", "medium"))], a, "service").verdict == "pass"
    assert check_agent([done("service", ("payment: 실패", "high"))], a, "service").verdict == "fail"


OWNED = Answer("s3", culprit="payment", traps=("checkout",), owners=("service", "dependency"))


def test_agent_not_owner_with_no_suspects_is_na():
    j = check_agent([done("infra", ("payment: 메모리 조금 오름", "low"))], OWNED, "infra")
    assert j.verdict == "n/a"


def test_owner_with_no_suspects_still_fails():
    assert check_agent([done("dependency")], OWNED, "dependency").verdict == "fail"


def test_agent_not_owner_still_fails_on_wrong_pick_and_passes_on_culprit():
    assert check_agent([done("infra", ("checkout: CPU 급증", "medium"))], OWNED, "infra").verdict == "fail"
    assert check_agent([done("infra", ("payment: 파드 재시작", "high"))], OWNED, "infra").verdict == "pass"


def test_without_owners_keeps_old_rule():
    assert check_agent([done("infra")], ANSWER, "infra").verdict == "fail"


def test_answer_file_reads_owners(tmp_path):
    base = {"scenario": "a", "flag": {}, "culprit": "x"}
    (tmp_path / "a.json").write_text(json.dumps({**base, "owners": ["infra"]}), encoding="utf-8")
    assert answers.load("a", tmp_path)[0].owners == ("infra",)
    (tmp_path / "a.json").write_text(json.dumps(base), encoding="utf-8")
    assert answers.load("a", tmp_path)[0].owners is None
    (tmp_path / "a.json").write_text(json.dumps({**base, "owners": ["db"]}), encoding="utf-8")
    with pytest.raises(ValueError):
        answers.load("a", tmp_path)


def test_agent_alias_counts_as_culprit():
    db = Answer("db", culprit="astronomy-db", traps=("product-catalog",), aliases=("postgresql",))
    assert check_agent([done("dependency", ("postgresql: 5432 연결 거부", "high"))], db, "dependency").verdict == "pass"
    assert "함정" in check_agent([done("service", ("product-catalog: DB 연결 실패", "high"))], db, "service").detail


def test_answer_file_reads_aliases(tmp_path):
    base = {"scenario": "a", "flag": {}, "culprit": "x"}
    (tmp_path / "a.json").write_text(json.dumps({**base, "aliases": ["y", "z"]}), encoding="utf-8")
    assert answers.load("a", tmp_path)[0].aliases == ("y", "z")
    (tmp_path / "a.json").write_text(json.dumps(base), encoding="utf-8")
    assert answers.load("a", tmp_path)[0].aliases == ()


def test_runs_save_and_load(tmp_path):
    ev = s.AgentStarted(at=AT, agent="service")
    snap = {"run_id": "run-001", "finished": False, "events": [ev.model_dump(mode="json")]}
    path = runs.save(snap, "s1", tmp_path)
    assert path.parent.name == "s1" and path.name.endswith("run-001.json")
    [(scenario, events, _)] = runs.load_all(tmp_path)
    assert scenario == "s1" and isinstance(events[0], s.AgentStarted)

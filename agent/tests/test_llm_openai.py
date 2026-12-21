"""llm_openai 테스트. 진짜 API 대신 정해 둔 응답을 돌려주는 가짜 client 를 쓴다."""

import asyncio
import json
from types import SimpleNamespace as NS

from agents import llm_openai
from agents.dependency import FinalReport, ToolRequest
from agents.toolbox import Toolbox


class FakeClient:
    def __init__(self, *messages):
        self.replies = list(messages)
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        return NS(choices=[NS(message=self.replies.pop(0))])


def tool_call(name, args):
    raw = args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)
    return NS(content=None, tool_calls=[NS(id="c1", type="function", function=NS(name=name, arguments=raw))])


def run(client, messages=None):
    llm = llm_openai.make_llm(client=client, model="m")
    msgs = messages or [{"role": "system", "content": "규칙"}, {"role": "user", "content": "알림"}]
    return asyncio.run(llm(msgs, Toolbox().specs()))


def test_tool_call_becomes_tool_request_without_thought():
    client = FakeClient(tool_call("search_traces", {"thought": "에러 트레이스를 본다", "service": "checkout", "errors_only": True}))
    step = run(client)
    assert step == ToolRequest(thought="에러 트레이스를 본다", tool="search_traces", args={"service": "checkout", "errors_only": True})
    sent = client.calls[0]["tools"]
    names = [t["function"]["name"] for t in sent]
    assert "submit_report" in names and "get_logs" in names
    get_logs = next(t for t in sent if t["function"]["name"] == "get_logs")["function"]["parameters"]
    assert "thought" in get_logs["properties"] and "thought" in get_logs["required"]


def test_submit_report_becomes_final_report():
    body = {"conclusion": "payment 실패율 51%", "suspects": [{"cause": "payment", "confidence": "high", "evidence_ids": ["a", "b"]}],
            "ruled_out": [], "unknowns": []}
    step = run(FakeClient(tool_call("submit_report", body)))
    assert isinstance(step, FinalReport)
    assert step.conclusion == "payment 실패율 51%" and step.suspects[0]["evidence_ids"] == ["a", "b"]


def test_bad_arguments_json_gives_empty_args():
    step = run(FakeClient(tool_call("get_trace", "{not json")))
    assert step == ToolRequest(thought="", tool="get_trace", args={})


def test_plain_json_text_is_read_as_report_and_other_text_is_kept():
    text = json.dumps({"conclusion": "결론", "suspects": [], "ruled_out": [], "unknowns": []}, ensure_ascii=False)
    step = run(FakeClient(NS(content=f"```json\n{text}\n```", tool_calls=None)))
    assert step == FinalReport(conclusion="결론")
    step = run(FakeClient(NS(content="잘 모르겠다", tool_calls=None)))
    assert isinstance(step, FinalReport) and step.conclusion == "잘 모르겠다" and step.unknowns


def test_history_is_converted_to_openai_tool_messages():
    history = [
        {"role": "system", "content": "규칙"},
        {"role": "user", "content": "알림"},
        {"role": "assistant", "content": json.dumps({"thought": "t", "tool": "get_trace", "args": {"trace_id": "ab"}})},
        {"role": "tool", "content": '{"records": []}'},
    ]
    client = FakeClient(tool_call("submit_report", {"conclusion": "x"}))
    run(client, history)
    sent = client.calls[0]["messages"]
    assistant, tool = sent[2], sent[3]
    assert assistant["tool_calls"][0]["function"]["name"] == "get_trace"
    assert json.loads(assistant["tool_calls"][0]["function"]["arguments"]) == {"thought": "t", "trace_id": "ab"}
    assert tool["tool_call_id"] == assistant["tool_calls"][0]["id"]


def test_no_sampling_params_for_claude():
    # Claude 4.7 이후 모델은 1보다 작은 temperature, 기본값이 아닌 top_p 를 400 으로 거절한다 (#25)
    client = FakeClient(tool_call("search_traces", {"thought": "본다", "service": "checkout"}))
    run(client)
    assert "temperature" not in client.calls[0] and "top_p" not in client.calls[0]

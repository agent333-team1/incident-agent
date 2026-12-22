"""담당 AI 의 주입형 llm(messages, tools) 을 OpenAI 호환 API(chat.completions)로 구현한다.

의존성 AI(agents/dependency.py)가 정해 둔 모양을 따른다.
- messages: {"role": system|user|assistant|tool, "content": 글}. assistant 는 {"thought","tool","args"} JSON 글이고
  바로 뒤 tool 이 그 결과다. OpenAI 규칙(tool_calls, tool_call_id)에 맞게 바꿔 보낸다.
- tools: Toolbox.specs(). 도구마다 "thought"(무엇을 확인하려는지 한 문장, 화면에 보임)를 필수 인자로 더하고,
  보고용 submit_report 함수를 더한다.
- 돌려주는 값: 도구 호출이면 ToolRequest, submit_report 나 글 답이면 FinalReport.

OPENAI_BASE_URL 을 주면 OpenAI 호환 서버(예: Ollama 의 /v1)로 보낸다. 모델은 OPENAI_MODEL (기본 gpt-4.1-mini).
"""

import json
import os
import re
from typing import Any

from agents.dependency import LLM, FinalReport, Message, ToolRequest

REPORT_TOOL = "submit_report"
_EVIDENCE = {"type": "array", "items": {"type": "string"}, "description": "도구가 돌려준 기록 id 그대로"}
REPORT_SPEC = {
    "type": "function",
    "function": {
        "name": REPORT_TOOL,
        "description": "조사를 마치고 지휘관에게 보고한다. 마지막에 꼭 한 번 부른다.",
        "parameters": {
            "type": "object",
            "properties": {
                "conclusion": {"type": "string", "description": "한 줄 결론. 무엇이 언제부터 어떻게, 숫자와 함께"},
                "suspects": {"type": "array", "items": {"type": "object", "properties": {
                    "cause": {"type": "string"}, "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                    "evidence_ids": _EVIDENCE}, "required": ["cause", "confidence", "evidence_ids"]}},
                "ruled_out": {"type": "array", "items": {"type": "object", "properties": {
                    "cause": {"type": "string"}, "reason": {"type": "string"}, "evidence_ids": _EVIDENCE},
                    "required": ["cause", "reason", "evidence_ids"]}},
                "unknowns": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["conclusion", "suspects", "ruled_out", "unknowns"],
        },
    },
}
THOUGHT = {"type": "string", "description": "이 도구로 무엇을 확인하려는지 한 문장. 화면에 그대로 보인다"}


def openai_tools(specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    tools = []
    for spec in specs:
        params = dict(spec["parameters"])
        params["properties"] = {"thought": THOUGHT, **params["properties"]}
        params["required"] = ["thought", *params.get("required", [])]
        tools.append({"type": "function", "function": {"name": spec["name"], "description": spec["description"],
                                                       "parameters": params}})
    return [*tools, REPORT_SPEC]


def openai_messages(messages: list[Message]) -> list[dict[str, Any]]:
    """assistant(JSON 글) + tool 짝을 OpenAI 의 tool_calls + tool_call_id 짝으로 바꾼다."""
    out: list[dict[str, Any]] = []
    pending: str | None = None
    for i, m in enumerate(messages):
        if m["role"] == "assistant":
            try:
                step = json.loads(m["content"])
                call_id = f"call_{i}"
                args = {"thought": step.get("thought", ""), **(step.get("args") or {})}
                out.append({"role": "assistant", "content": None, "tool_calls": [{
                    "id": call_id, "type": "function",
                    "function": {"name": step["tool"], "arguments": json.dumps(args, ensure_ascii=False, default=str)}}]})
                pending = call_id
                continue
            except (ValueError, KeyError, TypeError, AttributeError):
                out.append({"role": "assistant", "content": m["content"]})
                pending = None
                continue
        if m["role"] == "tool":
            if pending is None:  # 짝이 없는 결과는 사용자 글로 보낸다 (API 가 거부하지 않게)
                out.append({"role": "user", "content": f"[도구 결과] {m['content']}"})
            else:
                out.append({"role": "tool", "tool_call_id": pending, "content": m["content"]})
                pending = None
            continue
        out.append({"role": m["role"], "content": m["content"]})
    return out


def parse_args(raw: str | None) -> dict[str, Any]:
    try:
        value = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def report_from(body: dict[str, Any]) -> FinalReport:
    def as_list(key):
        value = body.get(key)
        return value if isinstance(value, list) else []

    return FinalReport(conclusion=str(body.get("conclusion") or ""), suspects=as_list("suspects"),
                       ruled_out=as_list("ruled_out"), unknowns=[str(u) for u in as_list("unknowns")])


def report_from_text(text: str) -> FinalReport:
    """도구를 부르지 않고 글로 답한 경우. JSON 이면 보고로 읽고, 아니면 글을 결론으로 두고 형식 문제를 남긴다."""
    match = re.search(r"\{.*\}", text, re.S)
    if match:
        try:
            body = json.loads(match.group(0))
            if isinstance(body, dict) and "conclusion" in body:
                return report_from(body)
        except json.JSONDecodeError:
            pass
    return FinalReport(conclusion=text.strip()[:300], unknowns=["보고가 정해진 형식(submit_report)이 아니었다"])


def default_client():
    from openai import AsyncOpenAI

    return AsyncOpenAI().chat.completions  # OPENAI_API_KEY, OPENAI_BASE_URL 을 SDK 가 읽는다


def make_llm(client=None, model: str | None = None) -> LLM:
    model = model or os.getenv("OPENAI_MODEL", "gpt-4.1-mini")

    async def llm(messages: list[Message], tools: list[dict[str, Any]]) -> ToolRequest | FinalReport:
        nonlocal client
        client = client or default_client()
        # temperature 는 보내지 않는다. Claude(OpenAI 호환 창구) 최근 모델은 1 미만을 거절한다 (#25)
        response = await client.create(model=model, messages=openai_messages(messages), tools=openai_tools(tools))
        message = response.choices[0].message
        if not message.tool_calls:
            return report_from_text(message.content or "")
        call = message.tool_calls[0]  # 한 번에 하나씩 처리한다. 나머지는 다음 차례에 다시 부르게 된다
        args = parse_args(call.function.arguments)
        if call.function.name == REPORT_TOOL:
            return report_from(args)
        thought = str(args.pop("thought", ""))
        return ToolRequest(thought=thought, tool=call.function.name, args=args)

    return llm

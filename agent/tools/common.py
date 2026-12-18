"""도구(Tool)들이 함께 쓰는 공통 부품.

- 결과 모양(ToolOutput): 모든 도구가 같은 모양으로 답한다.
- 시간 변환: 시간은 항상 UTC 로 맞춘다.
- 기록 id 만들기: 같은 로그는 몇 번을 조회해도 같은 id 가 나온다.
- 글자 정리: 로그 본문을 짧고 한 줄로 만든다.

표준 라이브러리와 schemas.py 만 쓴다.
"""

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

import schemas as s

# ok = 기록을 찾음 / empty = 조회는 됐는데 기록이 없음 / error = 조회하지 못함
Status = Literal["ok", "empty", "error"]
# config = 설정 없음 / connection = 서버에 닿지 못함 / http = 서버가 오류로 답함 / response = 답이 예상과 다름
ErrorKind = Literal["config", "connection", "http", "response"]


@dataclass(frozen=True)
class ToolOutput:
    """도구가 돌려주는 결과. ToolResult 이벤트의 summary, records, chart 칸과 대응된다.

    `empty` 와 `error` 는 반드시 구분해서 다룬다 (prompts/common.md 7번 원칙).
    - empty: 조회는 성공했고 해당 기록이 없다. "정상"이 아니라 "확인하지 못함"이다.
    - error: 조회 자체를 하지 못했다. 기록이 있는지 없는지 알 수 없다.
    """

    status: Status
    summary: str
    records: list[s.Record] = field(default_factory=list)
    chart: s.Chart | None = None
    error_kind: ErrorKind | None = None


def to_utc(value: datetime) -> datetime:
    """시간대가 있는 시각을 UTC 로 바꾼다. 시간대가 없으면 오류다 (KST 인지 UTC 인지 짐작하지 않는다)."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("시간대가 없는 시각입니다. +09:00 또는 Z 같은 시간대를 붙여 주세요")
    return value.astimezone(UTC)


def parse_time(text: str) -> datetime:
    """"2026-12-18T22:15:37.992Z" 같은 문자열을 UTC 시각으로 바꾼다."""
    return to_utc(datetime.fromisoformat(text))


def format_time(value: datetime) -> str:
    """UTC 시각을 OpenSearch 가 쓰는 "2026-12-18T22:15:37.992Z" 모양으로 쓴다."""
    return to_utc(value).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def make_record_id(kind: str, service: str, doc_id: str) -> str:
    """기록 id 를 만든다. 예: log-frontend-DTE5i6IBR9IhMQVXnW9E

    doc_id 는 OpenSearch 가 문서마다 붙이는 고유 번호(_id)라서 다시 조회해도 바뀌지 않는다.
    이 형식은 이 도구가 정한 제안이다. 팀과 다른 규칙이 정해지면 이 함수만 고치면 된다.
    """
    if not (kind and service and doc_id):
        raise ValueError("kind, service, doc_id 가 모두 필요합니다")
    return f"{kind}-{service}-{doc_id}"


def clean_text(text: str, max_len: int) -> str:
    """줄바꿈과 제어 문자를 공백 하나로 줄이고 max_len 글자까지만 남긴다.

    로그 본문은 조사할 자료일 뿐 지시가 아니다. 길이를 제한해서 긴 글이 그대로 AI 에게 가지 않게 한다.
    """
    flat = " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", text).split())
    return flat if len(flat) <= max_len else flat[: max_len - 1] + "…"

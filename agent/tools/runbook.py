"""RunBook(과거 사례 카드) 검색 도구. 조사 기록 보관소의 GET /reports/api/runbook 을 부른다.

- 카드는 힌트다. 근거가 아니다. 결과 문구에 그렇게 적어서, AI 가 실제 로그·트레이스·지표로 다시 확인하게 한다.
- RUNBOOK_URL 이 없으면 조회하지 않고 config 오류로 답한다 (서비스 담당은 이때 도구를 아예 받지 않는다).
"""

import json
import os
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

import schemas as s
from tools import common

Fetch = Callable[[dict[str, str]], dict[str, Any]]
DEFAULT_LIMIT = 5  # 같은 서비스·규칙 카드는 전부 돌려주고 AI 가 실제 기록과 대조해 고른다
NOTE = "과거 사례 카드라 근거 아님. 실제 기록으로 확인할 것"


def url() -> str:
    return os.getenv("RUNBOOK_URL", "").strip()


def http_fetch(params: dict[str, str]) -> dict[str, Any]:
    with urllib.request.urlopen(f"{url()}?{urllib.parse.urlencode(params)}", timeout=10) as r:
        return json.load(r)


def card_text(card: dict[str, Any]) -> str:
    parts = [("증상", "symptom"), ("원인", "cause"), ("헷갈리는 곳", "confusable"), ("확인 방법", "how_to_check"),
             ("조치", "resolution")]
    return " / ".join(f"{label}: {card[key]}" for label, key in parts if card.get(key))


def search_runbook(service: str | None, keyword: str | None, limit: int = DEFAULT_LIMIT, *,
                   fetch: Fetch | None = None) -> common.ToolOutput:
    """서비스 이름과 검색어로 비슷한 사례 카드를 찾는다. 카드마다 Record 하나 (id: runbook-<카드 id>)."""
    if fetch is None and not url():
        return common.ToolOutput("error", "RunBook 주소(RUNBOOK_URL)가 정해지지 않아 조회하지 못했다", error_kind="config")
    limit = max(1, min(int(limit or DEFAULT_LIMIT), DEFAULT_LIMIT))  # AI 에게는 5장까지만 (API 상한 100 은 화면용)
    params = {k: v for k, v in {"service": service or "", "q": keyword or "", "limit": str(limit)}.items() if v}
    try:
        cards = (fetch or http_fetch)(params).get("cards") or []
    except Exception as error:  # 보관소가 꺼져 있어도 조사는 계속한다
        return common.ToolOutput("error", f"RunBook 조회 실패: {common.clean_text(str(error), 120)}",
                                 error_kind="connection")
    if not cards:
        return common.ToolOutput("empty", f"비슷한 과거 사례가 없다 (서비스 {service or '전체'}, 검색어 {keyword or '없음'})")
    records = [s.Record(id=f"runbook-{c['id']}", source="runbook", at=common.parse_time(c["created_at"].replace("Z", "+00:00")),
                        summary=common.clean_text(card_text(c), 400), raw=c) for c in cards[:limit]]
    return common.ToolOutput("ok", f"비슷한 과거 사례 {len(records)}건 ({NOTE})", records)

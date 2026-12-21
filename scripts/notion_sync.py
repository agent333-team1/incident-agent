"""PR 상태를 노션 '할 일 보드' 카드에 옮긴다. .github/workflows/notion-sync.yml 이 부른다 (이슈 #15).

    PR 열림/다시 열림/초안 해제  → 상태 '진행 중', 메모 맨 앞에 "PR #13 · seonjuuuu · 열림"
    PR 머지                  → 상태 '완료',   메모 맨 앞에 "PR #13 · seonjuuuu · 머지 12/21"
    PR 머지 없이 닫힘          → 상태는 그대로, 메모 맨 앞에 "PR #13 · seonjuuuu · 닫힘"
    PR 본문 수정              → 새로 생긴 카드 링크에만 '열림' 처리 (이미 처리한 카드는 건드리지 않음)

카드는 PR 본문의 노션 링크로 찾는다. 링크가 여러 개면 모두 바꾼다.
초안(draft) PR 은 '진행 중'으로 바꾸지 않는다. 표준 라이브러리만 쓴다.
로컬 확인:  python3 scripts/notion_sync.py --self-test
"""

import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

API = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"
STATUS_PROP = "상태"
MEMO_PROP = "메모"
MEMO_LIMIT = 1900  # 노션 글 칸 하나는 2000자까지라 조금 남긴다
KST = timezone(timedelta(hours=9))

# notion.so/…/제목-<32자리> , app.notion.com/p/<32자리> , 하이픈 있는 UUID 모두 받는다
LINK = re.compile(
    r"https?://(?:[\w-]+\.)?notion\.(?:so|site|com)/[^\s)>\]]*?"
    r"([0-9a-f]{32}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})",
    re.IGNORECASE,
)


def page_ids(text: str | None) -> list[str]:
    """글 안의 노션 링크에서 페이지 ID 를 순서대로, 겹치지 않게 뽑는다."""
    seen: list[str] = []
    for match in LINK.finditer(text or ""):
        pid = match.group(1).replace("-", "").lower()
        if pid not in seen:
            seen.append(pid)
    return seen


def plan(action: str, merged: bool, draft: bool, body: str, body_before: str | None) -> tuple[list[str], str | None, str]:
    """무엇을 할지 정한다 → (바꿀 카드 ID들, 새 상태 또는 None, 메모에 붙일 말)."""
    ids = page_ids(body)
    if action == "closed":
        return ids, ("완료" if merged else None), ("머지 " + datetime.now(KST).strftime("%m/%d") if merged else "닫힘")
    if draft:
        return [], None, ""
    if action == "edited":
        before = set(page_ids(body_before)) if body_before is not None else set(ids)
        return [i for i in ids if i not in before], "진행 중", "열림"
    if action in ("opened", "reopened", "ready_for_review"):
        return ids, "진행 중", "열림"
    return [], None, ""


def memo_with(old: str, line: str) -> str:
    """메모 맨 앞에 한 줄을 넣는다. 같은 줄이 이미 있으면 그대로 둔다."""
    if line in old.splitlines():
        return old
    new = f"{line}\n{old}" if old else line
    return new[:MEMO_LIMIT]


def call(method: str, path: str, token: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(
        f"{API}{path}",
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "Authorization": f"Bearer {token}",
            "Notion-Version": NOTION_VERSION,
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as res:
        return json.load(res)


def plain(prop: dict | None) -> str:
    return "".join(part.get("plain_text", "") for part in (prop or {}).get("rich_text", []))


def update(pid: str, token: str, status: str | None, line: str) -> str:
    page = call("GET", f"/pages/{pid}", token)
    props = page.get("properties", {})
    if STATUS_PROP not in props or MEMO_PROP not in props:
        return f"{pid}: 할 일 보드 카드가 아니라 건너뜀 ('{STATUS_PROP}', '{MEMO_PROP}' 칸이 없음)"
    changes: dict = {MEMO_PROP: {"rich_text": [{"text": {"content": memo_with(plain(props[MEMO_PROP]), line)}}]}}
    current = (props[STATUS_PROP].get("status") or {}).get("name")
    # 이미 '완료'인 카드를 다른 PR 이 다시 '진행 중'으로 돌리지 않는다
    if status and not (current == "완료" and status == "진행 중"):
        changes[STATUS_PROP] = {"status": {"name": status}}
    call("PATCH", f"/pages/{pid}", token, {"properties": changes})
    after = changes.get(STATUS_PROP, {}).get("status", {}).get("name", current)
    return f"{pid}: 상태 {current} → {after}, 메모 '{line}'"


def main() -> int:
    env = os.environ
    token = env.get("NOTION_TOKEN", "")
    ids, status, what = plan(
        env.get("EVENT_ACTION", ""),
        env.get("PR_MERGED") == "true",
        env.get("PR_DRAFT") == "true",
        env.get("PR_BODY", ""),
        # 본문이 바뀐 수정일 때만 이전 본문을 넘긴다 (제목만 바꾼 수정이면 None)
        env.get("PR_BODY_BEFORE", "") if env.get("PR_BODY_CHANGED") == "true" else None,
    )
    if not ids:
        print("바꿀 노션 카드가 없습니다 (PR 본문에 노션 링크가 없거나, 초안이거나, 이미 처리한 링크)")
        return 0
    if not token:
        print("::warning::NOTION_TOKEN 이 없어 노션을 바꾸지 않았습니다 (저장소 Settings → Secrets 에 넣어 주세요)")
        return 0
    line = f"PR #{env.get('PR_NUMBER')} · {env.get('PR_AUTHOR')} · {what}"
    failed = False
    for pid in ids:
        try:
            print(update(pid, token, status, line))
        except urllib.error.HTTPError as error:
            detail = error.read().decode(errors="replace")[:300]
            # 404 는 보통 연결 키가 그 페이지에 초대되지 않은 경우다
            hint = " (노션에서 할 일 보드에 연결 키를 '연결'했는지 확인)" if error.code == 404 else ""
            print(f"::warning::{pid}: 노션 {error.code}{hint} {detail}")
            failed = True
        except urllib.error.URLError as error:
            print(f"::warning::{pid}: 노션에 연결하지 못함 {error.reason}")
            failed = True
    # 노션 문제로 PR 을 빨갛게 만들지 않는다. 경고만 남긴다
    if failed:
        print("일부 카드는 바꾸지 못했습니다. 위 경고를 확인해 주세요.")
    return 0


def self_test() -> None:
    a = "https://app.notion.com/p/43933019ef5881d8acc7c9dc9c00fcff"
    b = "https://www.notion.so/team/조사-목록-43c33019ef5881d0a168f37a39bfa782?pvs=4"
    c = "https://www.notion.so/43933019-ef58-8115-bfbc-d63f62c6544d"
    body = f"노션: {a}\n그리고 {b} , ({c}) 또 {a}"
    assert page_ids(body) == ["43933019ef5881d8acc7c9dc9c00fcff", "43c33019ef5881d0a168f37a39bfa782",
                              "43933019ef588115bfbcd63f62c6544d"], page_ids(body)
    assert page_ids("링크 없음 https://github.com/x/y/pull/3") == []
    assert plan("opened", False, False, body, None)[1:] == ("진행 중", "열림")
    assert plan("opened", False, True, body, None)[0] == []  # 초안은 건드리지 않음
    assert plan("closed", True, False, body, None)[1] == "완료"
    assert plan("closed", False, False, body, None)[1:] == (None, "닫힘")
    assert plan("edited", False, False, body, f"노션: {a}")[0] == ["43c33019ef5881d0a168f37a39bfa782",
                                                                   "43933019ef588115bfbcd63f62c6544d"]
    assert plan("edited", False, False, body, None)[0] == []  # 본문이 안 바뀐 수정(제목 등)
    assert memo_with("", "PR #1 · a · 열림") == "PR #1 · a · 열림"
    assert memo_with("PR #1 · a · 열림\n예전 메모", "PR #1 · a · 열림") == "PR #1 · a · 열림\n예전 메모"
    assert memo_with("예전 메모", "PR #1 · a · 머지 12/21") == "PR #1 · a · 머지 12/21\n예전 메모"
    assert len(memo_with("가" * 3000, "PR #1 · a · 열림")) == MEMO_LIMIT
    print("self-test ok")


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        self_test()
        sys.exit(0)
    sys.exit(main())

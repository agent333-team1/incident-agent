import asyncio
import logging
import os
from typing import Any
from datetime import datetime, timezone
from itertools import count
from typing import Literal

from fastapi import FastAPI, Header, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

import fake
import graph
import schemas as s

app = FastAPI(title="Incident Agent API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_origin_regex=r"https://incident-agent[a-z0-9-]*\.vercel\.app",
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

log = logging.getLogger("uvicorn.error")
MAX_KEPT = 100  # 메모리에만 두므로 서버를 다시 켜면 사라진다
investigations: dict[str, "Investigation"] = {}
numbers = count(1)


class Investigation:
    def __init__(self, run_id: str, request: s.StartRequest):
        self.id = run_id
        self.started_at = datetime.now(timezone.utc)
        self.alert = request.alert or fake.ALERT  # 비어 있으면 그래프와 같은 예시 알림을 쓴다
        self.events: list[s.Event] = []
        self.finished = False
        self.changed = asyncio.Condition()
        self.waiting: tuple[int, asyncio.Future[s.ApprovalRequest]] | None = None
        self.task = asyncio.create_task(self.run(request))

    async def add(self, event: s.Event) -> None:
        event.seq, event.run_id = len(self.events) + 1, self.id
        if isinstance(event, s.ApprovalRequested):
            # 화면이 승인 요청을 받는 순간부터 /approve 를 받을 수 있게 미리 준비한다
            self.waiting = (event.round, asyncio.get_running_loop().create_future())
        async with self.changed:
            self.events.append(event)
            self.finished = isinstance(event, s.Finished)
            self.changed.notify_all()

    async def run(self, request: s.StartRequest) -> None:
        try:
            async for event in graph.run(request, self.wait_approval):
                await self.add(event)
        except Exception:
            log.exception("조사 실패 %s", self.id)
            await self.add(s.Finished(at=datetime.now(timezone.utc), outcome="failed", message="조사 중 오류가 났습니다"))

    def summary(self) -> "InvestigationSummary":
        last = self.events[-1] if self.events else None
        if self.finished:
            status = "finished"
        elif self.waiting and not self.waiting[1].done():
            status = "waiting_approval"
        else:
            status = "running"
        return InvestigationSummary(
            run_id=self.id,
            alert=self.alert,
            started_at=self.started_at,
            status=status,
            outcome=last.outcome if isinstance(last, s.Finished) else None,
        )

    async def wait_approval(self, round: int) -> s.ApprovalRequest:
        if not self.waiting or self.waiting[0] != round:
            raise RuntimeError(f"{round}번째 승인 요청을 보내지 않고 답을 기다렸습니다")
        return await self.waiting[1]

    async def stream(self, after: int):
        while True:
            for event in self.events[after:]:
                after = event.seq
                yield f"id: {event.seq}\ndata: {event.model_dump_json()}\n\n"
            if self.finished and after >= len(self.events):
                return
            try:
                async with asyncio.timeout(15), self.changed:
                    await self.changed.wait_for(lambda: len(self.events) > after)
            except TimeoutError:
                yield ": 연결 유지\n\n"


class InvestigationSummary(BaseModel):
    """조사 목록의 한 줄. 화면 첫 페이지가 쓴다 (이슈 #12)."""

    run_id: str
    alert: s.Alert
    started_at: datetime
    status: Literal["running", "waiting_approval", "finished"]
    outcome: Literal["recovered", "manual", "uncertain", "failed"] | None


def find(run_id: str) -> Investigation:
    if run_id not in investigations:
        raise HTTPException(404, "없는 조사 번호입니다")
    return investigations[run_id]


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": os.getenv("APP_VERSION", "local")}


@app.post("/investigate", status_code=201)
async def start(request: s.StartRequest) -> s.StartResponse:
    """조사를 시작한다."""
    run_id = f"run-{next(numbers):03d}"
    investigations[run_id] = Investigation(run_id, request)
    while len(investigations) > MAX_KEPT:
        investigations.pop(next(iter(investigations))).task.cancel()
    return s.StartResponse(run_id=run_id, status_url=f"/status/{run_id}")


@app.get("/investigations")
def list_investigations() -> list[InvestigationSummary]:
    """서버가 들고 있는 조사를 최근 것부터 돌려준다. 감시 프로그램이 시작한 조사도 여기서 보인다."""
    return [found.summary() for found in reversed(investigations.values())]


@app.get(
    "/status/{run_id}",
    response_class=StreamingResponse,
    responses={200: {"model": s.AnyEvent, "description": "이벤트를 하나씩 보내는 SSE"}, 204: {"description": "더 보낼 이벤트 없음"}},
)
async def status(run_id: str, last_event_id: int = Header(default=0, ge=0)) -> Response:
    """진행 상황을 처음부터 실시간으로 보낸다. 끊겼다 다시 붙으면 못 받은 것부터 보낸다."""
    found = find(run_id)
    if found.finished and last_event_id >= len(found.events):
        return Response(status_code=204)  # 브라우저가 다시 연결하지 않게 한다
    return StreamingResponse(
        found.stream(last_event_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/runs/{run_id}")
def snapshot(run_id: str) -> dict[str, Any]:
    """지금까지의 이벤트를 한 번에 돌려준다. 대시보드가 SSE를 붙잡지 않고 지금 단계를 읽을 때 쓴다."""
    found = find(run_id)
    return {"run_id": run_id, "finished": found.finished,
            "events": [e.model_dump(mode="json") for e in found.events]}


@app.post("/approve/{run_id}", status_code=202)
async def approve(run_id: str, request: s.ApprovalRequest) -> dict[str, str]:
    """복구안을 승인하거나 반려한다."""
    found = find(run_id)
    if not found.waiting or found.waiting[1].done() or found.waiting[0] != request.round:
        raise HTTPException(409, "지금 기다리는 승인 요청이 아닙니다")
    found.waiting[1].set_result(request)
    return {"status": "accepted"}

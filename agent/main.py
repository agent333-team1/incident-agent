import asyncio
import logging
import os
from datetime import datetime, timezone
from itertools import count

from fastapi import FastAPI, Header, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

import fake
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
    def __init__(self, incident_id: str, request: s.StartRequest):
        self.id = incident_id
        self.events: list[s.Event] = []
        self.finished = False
        self.changed = asyncio.Condition()
        self.waiting: tuple[int, asyncio.Future[s.ApprovalRequest]] | None = None
        self.task = asyncio.create_task(self.run(request))

    async def add(self, event: s.Event) -> None:
        event.seq, event.incident_id = len(self.events) + 1, self.id
        async with self.changed:
            self.events.append(event)
            self.finished = isinstance(event, s.Finished)
            self.changed.notify_all()

    async def run(self, request: s.StartRequest) -> None:
        try:
            async for event in fake.run(request, self.wait_approval):
                await self.add(event)
        except Exception:
            log.exception("조사 실패 %s", self.id)
            await self.add(s.Finished(at=datetime.now(timezone.utc), outcome="failed", message="조사 중 오류가 났습니다"))

    async def wait_approval(self, round: int) -> s.ApprovalRequest:
        self.waiting = (round, asyncio.get_running_loop().create_future())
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


def find(incident_id: str) -> Investigation:
    if incident_id not in investigations:
        raise HTTPException(404, "없는 조사 번호입니다")
    return investigations[incident_id]


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": os.getenv("APP_VERSION", "local")}


@app.post("/investigations", status_code=201)
async def start(request: s.StartRequest) -> s.StartResponse:
    """조사를 시작한다."""
    incident_id = f"INC-{next(numbers):03d}"
    investigations[incident_id] = Investigation(incident_id, request)
    while len(investigations) > MAX_KEPT:
        investigations.pop(next(iter(investigations))).task.cancel()
    return s.StartResponse(incident_id=incident_id, events_url=f"/investigations/{incident_id}/events")


@app.get(
    "/investigations/{incident_id}/events",
    response_class=StreamingResponse,
    responses={200: {"model": s.AnyEvent, "description": "이벤트를 하나씩 보내는 SSE"}, 204: {"description": "더 보낼 이벤트 없음"}},
)
async def events(incident_id: str, last_event_id: int = Header(default=0, ge=0)) -> Response:
    """진행 상황을 처음부터 실시간으로 보낸다. 끊겼다 다시 붙으면 못 받은 것부터 보낸다."""
    found = find(incident_id)
    if found.finished and last_event_id >= len(found.events):
        return Response(status_code=204)  # 브라우저가 다시 연결하지 않게 한다
    return StreamingResponse(
        found.stream(last_event_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/investigations/{incident_id}/approval", status_code=202)
async def approve(incident_id: str, request: s.ApprovalRequest) -> dict[str, str]:
    """복구안을 승인하거나 반려한다."""
    found = find(incident_id)
    if not found.waiting or found.waiting[1].done() or found.waiting[0] != request.round:
        raise HTTPException(409, "지금 기다리는 승인 요청이 아닙니다")
    found.waiting[1].set_result(request)
    return {"status": "accepted"}

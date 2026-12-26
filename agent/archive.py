"""조사 기록 보관소 (이슈 #31). 에이전트 서버의 조사를 SQLite 에 쌓고 /reports 화면으로 보여 준다.

에이전트 서버는 조사를 메모리에만 들고 있어 다시 띄우면 사라진다 (run 번호도 run-001 부터 다시 센다).
그래서 (run_id, started_at) 을 한 조사로 보고 따로 저장한다.

    30초마다  GET {AGENT_API_URL}/investigations  → 바뀐 조사만 GET /runs/{id} 로 받아 저장
              GET {FAULT_SWITCH_URL}/faults        → 켜져 있던 장애와 켠 시각을 기록 (조사에 장애 이름을 붙인다)
    저장할 때  정답지(eval/answers/<장애>.json)가 있으면 eval/grader.py 로 채점해 같이 저장

    승인된 조사가 끝나면 RunBook 카드(증상, 원인, 확인 방법, 조치)로도 저장한다 (첫 내용은 RUNBOOK_SEED 의 사례 카드)

화면: /reports (목록, 상세). API: /reports/api/runs, /reports/api/runs/{key}, /reports/api/runbook?service=&q=
실행: uvicorn archive:from_env --factory --port 8002
"""

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import sqlite3
import urllib.request
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, RedirectResponse

log = logging.getLogger("archive")
HERE = Path(__file__).resolve().parent
FAULT_WINDOW = timedelta(minutes=15)  # 장애를 켠 뒤 이 안에 시작된 조사에 그 장애 이름을 붙인다
FINAL = {"finished"}

SCHEMA = """
create table if not exists runs (
  key text primary key,          -- <started_at>/<run_id>
  run_id text not null,
  started_at text not null,
  status text not null,
  outcome text,
  fault text,                    -- 장애 스위치 이름 (모르면 null)
  alert_service text,
  target text,                   -- 지휘관이 고른 원인 프로그램
  cause text,
  report_title text,
  event_count integer not null,
  grade text,                    -- 채점 결과 JSON (정답지가 없으면 null)
  events text not null,          -- GET /runs/{id} 의 events 원본
  saved_at text not null
);
create table if not exists faults (fault text not null, on_at text not null, primary key (fault, on_at));
create table if not exists runbook (  -- 장애 유형마다 1행
  id text primary key,           -- seed-<장애> 또는 rb-<원인 서비스>-<sig 해시>
  sig text not null unique,      -- 정규화 키: 원인 서비스|경보 규칙|대표 오류 문구 (사례 카드는 seed|<장애>)
  service text, rule text, signature text,
  symptom text, cause text, confusable text, how_to_check text, resolution text,
  source text not null,          -- seed 또는 처음 만든 run 번호
  created_at text not null, last_seen text not null,
  hits integer not null default 1 -- 같은 유형이 승인된 횟수
);
create table if not exists runbook_runs (  -- 조사마다 1행: 어느 카드에 해당하는지
  run_key text primary key,      -- runs.key (started_at/run_id)
  card_id text not null references runbook(id),
  at text not null
);
"""
CARD_FIELDS = ("symptom", "cause", "confusable", "how_to_check", "resolution")
EDITABLE = CARD_FIELDS  # 화면에서 사람이 고칠 수 있는 칸
_NOISE = re.compile(r"\d{4}-\d\d-\d\dt[\d:.]+z?|\d\d:\d\d(:\d\d)?|\b[0-9a-f]{8,}\b|[\d.]+%?|[^\w\s]")
_QUOTED = re.compile(r'["“”\'](.+?)["“”\']')


def norm(text: str) -> str:
    """검색·키에 쓰는 정규화: 소문자, 시각·숫자·퍼센트·긴 id·문장부호를 빼고 빈칸 하나로."""
    return " ".join(_NOISE.sub(" ", str(text or "").lower()).split())


_ERRORS = re.compile(r"connection refused|connection reset|no such host|timed? ?out|deadline exceeded|unavailable|"
                     r"out of memory|oomkilled|crashloopbackoff|invalid [a-z]+|not found|permission denied|"
                     r"too many connections|disk full|no space left")


def signature_of(cause: str, proof: list[str] = ()) -> str:
    """대표 오류 문구. 원인 글의 따옴표 안 첫 문구 (예: "Invalid token" → invalid token).
    없으면 근거 기록에서 처음 보이는 흔한 오류 문구 (예: connection refused). 그것도 없으면 빈 글자."""
    found = _QUOTED.search(cause or "")
    if found:  # 따옴표 문구 안에 흔한 오류 문구가 있으면 그것만 (조사마다 문구 길이가 달라도 같은 키가 되게)
        quoted = norm(found.group(1))
        known = _ERRORS.search(quoted)
        return known.group(0) if known else quoted
    hit = next((m for p in proof if (m := _ERRORS.search(norm(p)))), None)
    return hit.group(0) if hit else ""



def get_json(url: str, timeout: float = 10) -> Any:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.load(r)


def parse(at: str) -> datetime:
    return datetime.fromisoformat(at.replace("Z", "+00:00"))


class Store:
    def __init__(self, path: str | Path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def seen(self, key: str) -> tuple[str, int] | None:
        row = self.db.execute("select status, event_count from runs where key=?", (key,)).fetchone()
        return (row["status"], row["event_count"]) if row else None

    def note_fault(self, fault: str, on_at: str) -> None:
        self.db.execute("insert or ignore into faults values (?, ?)", (fault, on_at))
        self.db.commit()

    def fault_at(self, started_at: str) -> str | None:
        start = parse(started_at)
        best = None
        for row in self.db.execute("select fault, on_at from faults"):
            on = parse(row["on_at"])
            if on - timedelta(minutes=1) <= start <= on + FAULT_WINDOW and (best is None or on > best[1]):
                best = (row["fault"], on)
        return best[0] if best else None

    def save(self, row: dict[str, Any]) -> None:
        cols = ",".join(row)
        self.db.execute(f"insert or replace into runs ({cols}) values ({','.join('?' * len(row))})", list(row.values()))
        self.db.commit()

    def list(self) -> list[dict[str, Any]]:
        rows = self.db.execute("select * from runs order by started_at desc").fetchall()
        return [summary(dict(r)) for r in rows]

    def add_card(self, card: dict[str, Any]) -> None:
        cols = ("id", "sig", "service", "rule", "signature", *CARD_FIELDS, "source", "created_at", "last_seen")
        row = {**card, "last_seen": card.get("last_seen") or card.get("created_at")}
        self.db.execute(f"insert or ignore into runbook ({','.join(cols)}) values ({','.join('?' * len(cols))})",
                        [row.get(c) or "" for c in cols])
        self.db.commit()

    def get_card(self, card_id: str) -> dict[str, Any] | None:
        row = self.db.execute("select * from runbook where id=?", (card_id,)).fetchone()
        return dict(row) if row else None

    def card_of_run(self, run_key: str) -> dict[str, Any] | None:
        row = self.db.execute("select r.* from runbook r join runbook_runs x on x.card_id = r.id where x.run_key=?",
                              (run_key,)).fetchone()
        return dict(row) if row else None

    def record_run(self, run_key: str, card: dict[str, Any]) -> tuple[str, bool]:
        """승인된 조사를 RunBook 에 반영한다. 같은 sig 카드가 없으면 새로 넣고, 있으면 카드는 두고 hits·last_seen 만 올린다.
        같은 조사를 두 번 반영하지 않는다. (카드 id, 새로 만들었는지) 를 돌려준다."""
        found = self.db.execute("select id from runbook where sig=?", (card["sig"],)).fetchone()
        done = self.db.execute("select card_id from runbook_runs where run_key=?", (run_key,)).fetchone()
        if done:
            return done[0], False
        if found:
            card_id, new = found[0], False
            self.db.execute("update runbook set hits = hits + 1, last_seen = max(last_seen, ?) where id=?",
                            (card["created_at"], card_id))
        else:
            card_id, new = "rb-" + card["service"] + "-" + hashlib.sha1(card["sig"].encode()).hexdigest()[:8], True
            self.add_card({**card, "id": card_id})
        self.db.execute("insert into runbook_runs values (?,?,?)", (run_key, card_id, card["created_at"]))
        self.db.commit()
        return card_id, new

    def update_card(self, card_id: str, fields: dict[str, Any]) -> dict[str, Any] | None:
        """사람이 카드 글을 고친다. 고칠 수 있는 칸은 EDITABLE 만 (키·횟수는 그대로)."""
        changes = {k: str(v) for k, v in fields.items() if k in EDITABLE}
        if changes:
            self.db.execute(f"update runbook set {', '.join(f'{k}=?' for k in changes)} where id=?", [*changes.values(), card_id])
            self.db.commit()
        return self.get_card(card_id)

    def delete_card(self, card_id: str) -> bool:
        """카드와 그 카드로 이어진 조사 줄을 지운다. 조사 기록(runs) 자체는 남는다."""
        self.db.execute("delete from runbook_runs where card_id=?", (card_id,))
        gone = self.db.execute("delete from runbook where id=?", (card_id,)).rowcount
        self.db.commit()
        return bool(gone)

    def new_card(self, fields: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
        """사람이 카드를 직접 만든다. 같은 키가 이미 있으면 (그 카드, False)."""
        service, rule = str(fields.get("service") or ""), str(fields.get("rule") or "")
        signature = norm(fields.get("signature") or "") or signature_of(str(fields.get("cause") or ""))
        sig = f"{norm(service)}|{norm(rule)}|{signature}"
        if (row := self.db.execute("select id from runbook where sig=?", (sig,)).fetchone()):
            return self.get_card(row[0]), False
        card_id = "rb-" + service + "-" + hashlib.sha1(sig.encode()).hexdigest()[:8]
        at = datetime.now(UTC).isoformat()
        self.add_card({**{k: fields.get(k) for k in EDITABLE}, "id": card_id, "sig": sig, "service": service, "rule": rule,
                       "signature": signature, "source": "manual", "created_at": at})
        return self.get_card(card_id), True

    def seed_runbook(self, path: str | Path) -> int:
        """사례 카드 파일(eval/case_cards.json 모양)을 넣는다. 이미 있는 카드는 건너뛴다. '_' 로 시작하는 칸은 설명이다."""
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        cards = {k: v for k, v in data.items() if not k.startswith("_") and isinstance(v, dict) and v.get("cause")}
        at = datetime.now(UTC).isoformat()
        for name, card in cards.items():
            self.add_card({**card, "id": f"seed-{name}", "sig": f"seed|{name}", "service": "", "source": "seed", "created_at": at})
        return len(cards)

    def search_runbook(self, service: str = "", keyword: str = "", limit: int = 5) -> "list[dict[str, Any]]":
        """정규화한 글끼리 대조한다: 원인 서비스가 같으면 +3, 서비스 이름이 글에 있으면 +2,
        검색어 낱말이 대표 오류 문구에 있으면 +2, 카드 글에 있으면 +1. 같은 점수면 자주 본 카드 먼저. 둘 다 없으면 전부."""
        rows = [dict(r) for r in self.db.execute("select * from runbook order by hits desc, last_seen desc")]
        if not service and not keyword:
            return rows
        svc, words = norm(service), [w for w in norm(keyword).split() if len(w) > 1]

        def score(card: dict[str, Any]) -> int:
            text = norm(" ".join(str(card.get(f) or "") for f in ("service", "rule", *CARD_FIELDS)))
            sig = str(card.get("signature") or "")
            hit = (3 * (svc == norm(card.get("service") or "")) + 2 * (svc in text)) if svc else 0
            return hit + sum(2 * (w in sig) + (w in text) for w in words)

        ranked = sorted(((score(c), c) for c in rows), key=lambda x: -x[0])
        return [c for n, c in ranked if n > 0][:limit]

    def get(self, key: str) -> dict[str, Any] | None:
        row = self.db.execute("select * from runs where key=?", (key,)).fetchone()
        if not row:
            return None
        out = summary(dict(row))
        out["events"] = json.loads(row["events"])
        return out


def is_real(events: list[dict[str, Any]], started_at: str) -> bool:
    """진짜 AI 가 조사했는지. 가짜 대본의 도구 호출은 예시 날짜(12/17)에 찍히고, 진짜는 조사한 날에 찍힌다."""
    day = (started_at or "")[:10]
    return any(e.get("type") == "tool_call" and str(e.get("at", ""))[:10] == day for e in events)


def summary(row: dict[str, Any]) -> dict[str, Any]:
    since = os.getenv("ARCHIVE_SHOW_SINCE", "")  # 이 시각 이후 조사만 기본 목록에 보인다 (지우지 않고 숨김)
    row["shown"] = not since or str(row.get("started_at", "")) >= since
    if "events" in row:
        row["real"] = is_real(json.loads(row["events"]), row.get("started_at", ""))
    row = {k: v for k, v in row.items() if k != "events"}
    row["grade"] = json.loads(row["grade"]) if row.get("grade") else None
    return row


def digest(events: list[dict[str, Any]]) -> dict[str, Any]:
    """목록에 보일 칸을 이벤트에서 뽑는다."""
    out: dict[str, Any] = {"alert_service": None, "target": None, "cause": None, "report_title": None, "outcome": None}
    for e in events:
        t = e.get("type")
        if t == "alert_received":
            out["alert_service"] = e["alert"]["service"]
        elif t == "analysis_done":
            out["target"] = e["diagnosis"].get("target")
            out["cause"] = e["diagnosis"].get("cause")
        elif t == "report_ready":
            out["report_title"] = e["report"].get("title")
            out["cause"] = out["cause"] or e["report"].get("cause")
        elif t == "finished":
            out["outcome"] = e.get("outcome")
    return out


def runbook_used(events: list[dict[str, Any]]) -> dict[str, str]:
    """RunBook 을 참고했는지. 카드를 1장 이상 읽었으면 pass, 찾았는데 없으면 fail, 찾지 않았으면 n/a."""
    calls = {e.get("call_id") for e in events if e.get("type") == "tool_call" and e.get("tool") == "search_runbook"}
    if not calls:
        return {"verdict": "n/a", "detail": "RunBook 을 찾지 않았다 (꺼져 있거나 쓰지 않음)"}
    cards = [r for e in events if e.get("type") == "tool_result" and e.get("call_id") in calls for r in e.get("records", [])]
    if not cards:
        return {"verdict": "fail", "detail": f"RunBook 을 {len(calls)}번 찾았지만 맞는 카드가 없었다"}
    names = ", ".join(sorted({str(r.get("id", "")).removeprefix("runbook-") for r in cards}))
    return {"verdict": "pass", "detail": f"RunBook 카드 {len(cards)}장을 읽었다 ({names})"}


def grade(fault: str | None, events: list[dict[str, Any]], answers_dir: Path) -> dict[str, Any] | None:
    """정답지가 있는 장애만 지은님 채점기로 채점한다. 채점기가 실패해도 보관은 계속한다."""
    if not fault or not (answers_dir / f"{fault}.json").exists():
        return None
    try:
        from eval import answers, grader
        answer, _ = answers.load(fault, answers_dir)
        result = grader.grade_run(grader.events_from_dicts(events), answer)
        out = {j: {"verdict": v.verdict, "detail": v.detail} for j, v in result.judgments.items()}
        return {**out, "runbook": runbook_used(events)}
    except Exception as error:  # 채점기 형식이 바뀌어도 보관소는 멈추지 않는다
        log.warning("채점 실패 %s: %s", fault, error)
        return {"error": {"verdict": "unverifiable", "detail": f"{type(error).__name__}: {error}"}}


def runbook_card(run_id: str, started_at: str, events: list[dict[str, Any]]) -> dict[str, Any] | None:
    """승인받은 조사를 카드로 만든다. 원인을 정하지 못했거나 승인받지 못했으면 None."""
    alert = next((e["alert"] for e in events if e.get("type") == "alert_received"), {})
    diag = next((e["diagnosis"] for e in reversed(events) if e.get("type") == "analysis_done"), None)
    approved = any(e.get("type") == "approval_decided" and e.get("decision") == "approved" for e in events)
    if not diag or not approved:
        return None
    records = {r["id"]: r.get("summary", "") for e in events if e.get("type") == "tool_result" for r in e.get("records", [])}
    proof = [records[i] for i in diag.get("evidence_ids", []) if records.get(i)][:2]
    plan = next((e["plan"].get("title", "") for e in events if e.get("type") == "approval_requested"), "")
    service, rule = diag.get("target") or "", str(alert.get("rule") or "")
    signature = signature_of(diag.get("cause", ""), [records[i] for i in diag.get("evidence_ids", []) if records.get(i)])
    return {
        "sig": f"{norm(service)}|{norm(rule)}|{signature}", "service": service, "rule": rule, "signature": signature,
        "source": run_id,
        "symptom": " ".join(str(alert.get(k) or "") for k in ("service", "rule")).strip(),
        "cause": diag.get("cause", ""), "confusable": "", "how_to_check": " / ".join(proof),
        "resolution": plan, "created_at": started_at,
    }


class Collector:
    def __init__(self, store: Store, agent_url: str, fault_url: str | None, answers_dir: Path, fetch=get_json) -> None:
        self.store, self.agent_url, self.fault_url = store, agent_url.rstrip("/"), (fault_url or "").rstrip("/")
        self.answers_dir, self.fetch = answers_dir, fetch

    def tick(self) -> int:
        """한 번 돌고, 새로 저장하거나 고친 조사 수를 돌려준다."""
        if self.fault_url:
            try:
                for f in self.fetch(f"{self.fault_url}/faults"):
                    if f.get("active") and f.get("on_at"):
                        self.store.note_fault(f["id"], f["on_at"])
            except Exception as error:
                log.warning("장애 스위치 조회 실패: %s", error)
        changed = 0
        for item in self.fetch(f"{self.agent_url}/investigations"):
            key = f"{item['started_at']}/{item['run_id']}"
            before = self.store.seen(key)
            if before and before[0] in FINAL:
                continue
            snap = self.fetch(f"{self.agent_url}/runs/{item['run_id']}")
            events = snap["events"]
            if before == (item["status"], len(events)):
                continue
            fault = self.store.fault_at(item["started_at"])
            self.store.save({
                "key": key, "run_id": item["run_id"], "started_at": item["started_at"], "status": item["status"],
                "fault": fault, **digest(events), "event_count": len(events),
                "grade": json.dumps(grade(fault, events, self.answers_dir), ensure_ascii=False) if fault else None,
                "events": json.dumps(events, ensure_ascii=False), "saved_at": datetime.now(UTC).isoformat(),
            })
            if item["status"] in FINAL and (card := runbook_card(item["run_id"], item["started_at"], events)):
                card_id, new = self.store.record_run(key, card)
                log.info("RunBook %s %s", "새 카드" if new else "같은 유형 +1", card_id)
            changed += 1
            log.info("저장 %s (%s, 이벤트 %d개, 장애 %s)", key, item["status"], len(events), fault)
        return changed


def create_app(store: Store, collector: Collector | None, interval: float = 30) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI):
        task = None
        if collector:
            async def loop() -> None:
                while True:
                    try:
                        await asyncio.to_thread(collector.tick)
                    except Exception as error:
                        log.warning("수집 실패: %s", error)
                    await asyncio.sleep(interval)
            task = asyncio.create_task(loop())
        yield
        if task:
            task.cancel()

    app = FastAPI(title="조사 기록 보관소", lifespan=lifespan)

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok"}

    @app.get("/reports", include_in_schema=False)
    def page() -> FileResponse:
        return FileResponse(HERE / "archive.html", media_type="text/html; charset=utf-8")

    @app.get("/reports/control", include_in_schema=False)
    def control() -> FileResponse:
        return FileResponse(HERE / "control.html", media_type="text/html; charset=utf-8")

    @app.get("/", include_in_schema=False)
    def root() -> RedirectResponse:
        return RedirectResponse("/reports")

    @app.get("/reports/api/runs")
    def runs() -> list[dict[str, Any]]:
        return store.list()

    @app.get("/reports/api/runs/{key:path}")
    def run(key: str) -> dict[str, Any]:
        found = store.get(key)
        if not found:
            raise HTTPException(404, "없는 조사입니다")
        return found

    @app.get("/reports/api/runbook")
    def runbook(service: str = "", q: str = "", limit: int = 5) -> dict[str, Any]:
        return {"cards": store.search_runbook(service, q, max(1, min(limit, 100)))}  # 화면은 100장까지 (AI 도구는 5장)

    @app.get("/reports/api/runbook/run/{run_key:path}")
    def runbook_of_run(run_key: str) -> dict[str, Any]:
        """이 조사가 RunBook 에 들어갔는지 (승인 화면의 'RunBook 에 저장됨' 표시용). run_key 는 started_at/run_id."""
        found = store.card_of_run(run_key)
        if not found:
            raise HTTPException(404, "RunBook 에 없는 조사입니다")
        return found

    @app.get("/reports/api/runbook/{card_id:path}")
    def runbook_card_of(card_id: str) -> dict[str, Any]:
        """카드 하나."""
        found = store.get_card(card_id)
        if not found:
            raise HTTPException(404, "없는 카드입니다")
        return found

    def admin(key: str | None) -> None:
        """쓰기 API 는 RUNBOOK_ADMIN_KEY 가 있을 때만 켜지고, X-Admin-Key 헤더가 같아야 한다."""
        want = os.getenv("RUNBOOK_ADMIN_KEY", "")
        if not want:
            raise HTTPException(403, "RunBook 쓰기 API 가 꺼져 있습니다 (RUNBOOK_ADMIN_KEY 없음)")
        if not key or not hmac.compare_digest(key.encode(), want.encode()):
            raise HTTPException(401, "관리 키가 맞지 않습니다")

    @app.post("/reports/api/runbook", status_code=201)
    def runbook_create(fields: dict[str, Any] = Body(...), x_admin_key: str | None = Header(None)) -> dict[str, Any]:
        """카드 직접 추가. 칸: service, rule, signature(없으면 cause 의 따옴표 문구), symptom, cause, confusable, how_to_check, resolution."""
        admin(x_admin_key)
        if not fields.get("service") or not fields.get("cause"):
            raise HTTPException(422, "service 와 cause 는 꼭 있어야 합니다")
        card, new = store.new_card(fields)
        if not new:
            raise HTTPException(409, f"같은 유형 카드가 이미 있습니다: {card['id']}")
        return card

    @app.patch("/reports/api/runbook/{card_id:path}")
    def runbook_update(card_id: str, fields: dict[str, Any] = Body(...), x_admin_key: str | None = Header(None)) -> dict[str, Any]:
        """카드 글 고치기. 고칠 수 있는 칸: symptom, cause, confusable, how_to_check, resolution."""
        admin(x_admin_key)
        if not store.get_card(card_id):
            raise HTTPException(404, "없는 카드입니다")
        if not set(fields) & set(EDITABLE):
            raise HTTPException(422, f"고칠 수 있는 칸: {', '.join(EDITABLE)}")
        return store.update_card(card_id, fields)

    @app.delete("/reports/api/runbook/{card_id:path}")
    def runbook_delete(card_id: str, x_admin_key: str | None = Header(None)) -> dict[str, Any]:
        """카드 지우기 (이어진 조사 줄도 함께). 조사 기록은 남는다."""
        admin(x_admin_key)
        if not store.delete_card(card_id):
            raise HTTPException(404, "없는 카드입니다")
        return {"deleted": card_id}

    return app


def from_env() -> FastAPI:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    store = Store(os.getenv("ARCHIVE_DB", "/data/archive.db"))
    if seed := os.getenv("RUNBOOK_SEED"):
        log.info("RunBook 사례 카드 %d장 확인", store.seed_runbook(seed))
    collector = Collector(store, os.getenv("AGENT_API_URL", "https://agent-api.sunghoyaaa.com"),
                          os.getenv("FAULT_SWITCH_URL"), Path(os.getenv("ANSWERS_DIR", str(HERE.parent / "eval" / "answers"))))
    return create_app(store, collector, float(os.getenv("ARCHIVE_INTERVAL_SEC", "30")))

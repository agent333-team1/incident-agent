"""장애 스위치 서버. 화면의 버튼으로 OTel Demo 에 실제 장애를 켜고 끈다 (이슈 #24).

창구
  GET  /faults             12개 목록과 상태
  POST /faults/{id}/on     켜기 (다른 장애가 켜져 있으면 409)
  POST /faults/{id}/off    끄기
  POST /faults/reset       모두 끄기
  GET  /healthz            살아 있는지 (토큰 없이)

장애를 내는 방법은 두 가지다.
  플래그   flagd-ui 의 /api/read, /api/write 로 그 플래그의 defaultVariant 만 바꾼다
  파드 0개 쿠버네티스 API 로 디플로이먼트 복제 수를 0 으로 (끌 때 1)

켜진 상태는 메모리가 아니라 실제 값(플래그 값, 복제 수)에서 읽는다. 서버 밖에서 켠 장애도 켜진 것으로 본다.
켠 장애는 FAULT_AUTO_OFF_SEC(기본 600초) 뒤 자동으로 끈다.

환경 변수
  FAULT_TOKEN          선택. 정하면 요청에 Authorization: Bearer 값이 있어야 한다. 비우면 토큰 없이 부른다
  FLAGD_UI_URL         기본 http://flagd.otel-demo.svc:4000
  FAULT_NAMESPACE      기본 otel-demo
  FAULT_AUTO_OFF_SEC   기본 600
  FAULT_CORS_ORIGINS   쉼표로 구분. 기본 *
  AGENT_API_URL        선택. 있으면 장애를 켤 때 router(POST /investigate)로 조사를 바로 시작시킨다 (#28)
  KUBERNETES_SERVICE_HOST/PORT  파드 안에서는 쿠버네티스가 넣어 준다. 토큰과 CA 는 서비스 계정 파일을 쓴다
"""

import asyncio
import hmac
import json
import logging
import os
import ssl
import time
import urllib.request
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Protocol

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware

log = logging.getLogger("fault_switch")


@dataclass(frozen=True)
class Fault:
    id: str
    name: str
    flag: str | None = None  # 플래그로 내는 장애
    variant: str | None = None  # 켤 때 값 (끌 때는 off)
    deploy: str | None = None  # 파드 0개로 내는 장애
    symptom: str = "frontend"  # router 에 알릴 서비스: 정답이 아니라 처음 증상이 보이는 곳 (평가셋 관찰)

    def is_on(self, flags: dict[str, str], replicas: dict[str, int]) -> bool:
        if self.flag:
            return flags.get(self.flag, "off") != "off"
        return replicas.get(self.deploy, 1) == 0


# id 는 평가셋(#19) 정답지 이름과 같다
FAULTS: dict[str, Fault] = {f.id: f for f in [
    Fault("payment-failure", "결제 실패", flag="paymentFailure", variant="50%", symptom="checkout"),
    Fault("payment-unreachable", "결제 서버 연결 불가", flag="paymentUnreachable", variant="on", symptom="checkout"),
    Fault("payment-down", "결제 서버 꺼짐", deploy="payment", symptom="checkout"),
    Fault("product-catalog-lock", "상품 조회 지연", flag="productCatalogLockContention", variant="on"),
    Fault("product-catalog-failure", "상품 조회 실패", flag="productCatalogFailure", variant="on"),
    Fault("cart-failure", "장바구니 실패", flag="cartFailure", variant="50%", symptom="checkout"),
    Fault("ad-failure", "광고 실패", flag="adFailure", variant="on"),
    Fault("recommendation-cache", "추천 캐시 누수", flag="recommendationCacheFailure", variant="on"),
    Fault("kafka-queue", "주문 큐 지연", flag="kafkaQueueProblems", variant="5sec", symptom="checkout"),
    Fault("kafka-consumer-dead", "주문 소비 멈춤", flag="kafkaConsumerDead", variant="on", symptom="checkout"),
    Fault("traffic-flood", "요청 폭주", flag="loadGeneratorFloodHomepage", variant="on"),
    Fault("db-down", "DB 죽이기", deploy="astronomy-db", symptom="product-catalog"),
]}


class Flags(Protocol):
    def read(self) -> dict[str, str]: ...  # 플래그 이름 → 지금 값
    def set(self, flag: str, variant: str) -> None: ...


class Scale(Protocol):
    def get(self, name: str) -> int: ...
    def set(self, name: str, n: int) -> None: ...


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Switchboard:
    """장애를 한 번에 하나만 켜고, 일정 시간 뒤 끈다."""

    def __init__(self, flags: Flags, scale: Scale, auto_off_sec: float = 600,
                 notify: Callable[[dict], str | None] | None = None, retry_sec: float = 5):
        self.flags, self.scale, self.auto_off_sec, self.notify = flags, scale, auto_off_sec, notify
        self.retry_sec = retry_sec
        self.on_at: dict[str, str] = {}
        self.timers: dict[str, asyncio.Task] = {}
        self.lock = asyncio.Lock()

    def _active(self) -> list[str]:
        flags = self.flags.read()
        replicas = {f.deploy: self.scale.get(f.deploy) for f in FAULTS.values() if f.deploy}
        return [f.id for f in FAULTS.values() if f.is_on(flags, replicas)]

    def list(self) -> list[dict]:
        active = set(self._active())
        return [{"id": f.id, "name": f.name, "active": f.id in active,
                 "on_at": self.on_at.get(f.id) if f.id in active else None} for f in FAULTS.values()]

    def _switch(self, fault: Fault, on: bool) -> None:
        if fault.flag:
            self.flags.set(fault.flag, fault.variant if on else "off")
        else:
            self.scale.set(fault.deploy, 0 if on else 1)

    async def on(self, fault_id: str) -> dict:
        fault = get(fault_id)
        async with self.lock:
            active = self._active()
            others = [a for a in active if a != fault_id]
            if others:
                raise HTTPException(409, f"이미 켜진 장애가 있어요: {', '.join(others)}")
            run_id = None
            if fault_id not in active:
                self._switch(fault, True)
                self.on_at[fault_id] = now()
                log.info("on %s", fault_id)
                run_id = await self._notify(fault)
            self.on_at.setdefault(fault_id, now())
            if fault_id not in self.timers:
                self.timers[fault_id] = asyncio.create_task(self._auto_off(fault_id))
            return {"id": fault_id, "active": True, "on_at": self.on_at[fault_id], "run_id": run_id}

    async def _notify(self, fault: Fault) -> str | None:
        """router 에 조사를 바로 시작시킨다. 실패해도 장애는 켜진 채로 둔다."""
        if not self.notify:
            return None
        alert = {"source": "manual", "service": fault.symptom, "rule": "manual", "value": "장애 UI 조사 요청", "fired_at": now()}
        try:
            return await asyncio.to_thread(self.notify, alert)
        except Exception as error:
            log.warning("router 알림 실패 (%s): %s", fault.id, error)
            return None

    async def _auto_off(self, fault_id: str) -> None:
        await asyncio.sleep(self.auto_off_sec)
        me = asyncio.current_task()
        while True:
            log.info("auto off %s", fault_id)
            try:
                await self.off(fault_id)
                return
            except Exception as error:  # flagd·쿠버네티스가 잠깐 안 되면 꺼질 때까지 다시 한다
                log.warning("auto off 실패, %s초 뒤 다시 (%s): %s", self.retry_sec, fault_id, error)
                self.timers[fault_id] = me  # 사람이 끄면 이 재시도도 멈춘다
                await asyncio.sleep(self.retry_sec)

    async def resume(self) -> None:
        """서버가 다시 켜졌을 때 이미 켜져 있는 장애에 자동 끄기 타이머를 다시 건다. 켠 시각은 다시 켜진 시각으로 본다."""
        while True:
            try:
                active = self._active()
                break
            except Exception as error:
                log.warning("켜진 장애를 읽지 못해 %s초 뒤 다시: %s", self.retry_sec, error)
                await asyncio.sleep(self.retry_sec)
        for fault_id in active:
            if fault_id not in self.timers:
                self.on_at.setdefault(fault_id, now())
                self.timers[fault_id] = asyncio.create_task(self._auto_off(fault_id))
                log.info("timer restored %s", fault_id)

    async def off(self, fault_id: str) -> dict:
        fault = get(fault_id)
        async with self.lock:
            timer = self.timers.pop(fault_id, None)
            if timer and timer is not asyncio.current_task():  # 자동 끄기가 자기 자신을 취소하지 않게
                timer.cancel()
            self._switch(fault, False)
            self.on_at.pop(fault_id, None)
            log.info("off %s", fault_id)
            return {"id": fault_id, "active": False, "off_at": now()}

    async def reset(self) -> dict:
        for fault_id in self._active():
            await self.off(fault_id)
        return {"active": self._active()}


def get(fault_id: str) -> Fault:
    if fault_id not in FAULTS:
        raise HTTPException(404, f"없는 장애예요: {fault_id}")
    return FAULTS[fault_id]


def create_app(board: Switchboard, token: str, cors_origins: list[str] | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI):
        task = asyncio.create_task(board.resume())
        yield
        task.cancel()

    app = FastAPI(title="장애 스위치", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=cors_origins or ["*"],
                       allow_methods=["GET", "POST"], allow_headers=["Authorization", "Content-Type"])

    def check(authorization: str = Header(default="")) -> None:
        if not token:  # 토큰을 안 정하면 누구나 부를 수 있다
            return
        if not hmac.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
            raise HTTPException(401, "토큰이 맞지 않아요")

    @app.get("/healthz")
    def healthz() -> dict:
        return {"ok": True}

    @app.get("/faults", dependencies=[Depends(check)])
    def list_faults() -> list[dict]:
        return board.list()

    # reset 이 {id} 보다 먼저 와야 한다
    @app.post("/faults/reset", dependencies=[Depends(check)])
    async def reset() -> dict:
        return await board.reset()

    @app.post("/faults/{fault_id}/on", dependencies=[Depends(check)])
    async def on(fault_id: str) -> dict:
        return await board.on(fault_id)

    @app.post("/faults/{fault_id}/off", dependencies=[Depends(check)])
    async def off(fault_id: str) -> dict:
        return await board.off(fault_id)

    return app


# ---- 진짜 창구 (파드 안에서) ----

class FlagdUi:
    """flagd-ui 의 /api/read, /api/write. 다른 플래그는 그대로 두고 하나의 defaultVariant 만 바꾼다."""

    def __init__(self, url: str):
        self.url = url.rstrip("/")

    def _flags(self) -> dict:
        with urllib.request.urlopen(f"{self.url}/api/read", timeout=10) as r:
            return json.load(r)["flags"]

    def read(self) -> dict[str, str]:
        return {name: f.get("defaultVariant", "off") for name, f in self._flags().items()}

    def set(self, flag: str, variant: str) -> None:
        flags = self._flags()
        if variant not in flags[flag]["variants"]:
            raise ValueError(f"{flag} 에 {variant} 값이 없어요")
        flags[flag]["defaultVariant"] = variant
        body = json.dumps({"data": {"$schema": "https://flagd.dev/schema/v0/flags.json", "flags": flags}}).encode()
        req = urllib.request.Request(f"{self.url}/api/write", data=body, method="POST",
                                     headers={"Content-Type": "application/json", "Accept": "application/json"})
        urllib.request.urlopen(req, timeout=10).close()
        # flagd-ui 는 쓰기를 나중에 처리한다. 바뀐 값이 읽힐 때까지 잠깐 기다린다
        for _ in range(20):
            if self.read().get(flag) == variant:
                return
            time.sleep(0.1)
        raise RuntimeError(f"{flag} 값이 {variant} 로 바뀌지 않았어요")


SA = "/var/run/secrets/kubernetes.io/serviceaccount"


class KubeScale:
    """서비스 계정으로 deployments/scale 을 읽고 바꾼다."""

    def __init__(self, namespace: str):
        host, port = os.environ["KUBERNETES_SERVICE_HOST"], os.environ["KUBERNETES_SERVICE_PORT"]
        self.base = f"https://{host}:{port}/apis/apps/v1/namespaces/{namespace}/deployments"
        self.ctx = ssl.create_default_context(cafile=f"{SA}/ca.crt")

    def _call(self, name: str, method: str = "GET", body: dict | None = None) -> dict:
        with open(f"{SA}/token") as f:
            token = f.read().strip()
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/merge-patch+json"
        req = urllib.request.Request(f"{self.base}/{name}/scale", method=method, headers=headers,
                                     data=json.dumps(body).encode() if body is not None else None)
        with urllib.request.urlopen(req, timeout=10, context=self.ctx) as r:
            return json.load(r)

    def get(self, name: str) -> int:
        return self._call(name)["spec"].get("replicas", 0)

    def set(self, name: str, n: int) -> None:
        self._call(name, "PATCH", {"spec": {"replicas": n}})


def router_notify(agent_api_url: str) -> Callable[[dict], str | None]:
    """POST <AGENT_API_URL>/investigate {"alert": ...} 를 보내고 run_id 를 돌려준다."""
    url = agent_api_url.rstrip("/") + "/investigate"

    def notify(alert: dict) -> str | None:
        req = urllib.request.Request(url, data=json.dumps({"alert": alert}).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r).get("run_id")

    return notify


def from_env() -> FastAPI:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    board = Switchboard(FlagdUi(os.getenv("FLAGD_UI_URL", "http://flagd.otel-demo.svc:4000")),
                        KubeScale(os.getenv("FAULT_NAMESPACE", "otel-demo")),
                        auto_off_sec=float(os.getenv("FAULT_AUTO_OFF_SEC", "600")),
                        notify=router_notify(api) if (api := os.getenv("AGENT_API_URL", "").strip()) else None)
    origins = [o.strip() for o in os.getenv("FAULT_CORS_ORIGINS", "*").split(",") if o.strip()]
    return create_app(board, os.getenv("FAULT_TOKEN", ""), origins)
